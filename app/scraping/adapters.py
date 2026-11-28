"""Source-specific parsers. Each adapter only knows how to read one site layout.

Adding a diocese is usually a config change in ``registry.py``; a new Python
adapter is only needed when the upstream site uses a layout not covered here.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlparse

from bs4 import BeautifulSoup

from .http import FetchError, Fetcher
from .normalize import (
    DAY_LABELS,
    build_entries,
    classify_kind,
    make_entry,
    parse_days,
    parse_time,
)
from .state_seeds import STATE_SEEDS, StateSeed

_STATE_NAMES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR",
    "california": "CA", "colorado": "CO", "connecticut": "CT", "delaware": "DE",
    "district of columbia": "DC", "florida": "FL", "georgia": "GA", "hawaii": "HI",
    "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
    "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
    "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE",
    "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ",
    "new mexico": "NM", "new york": "NY", "north carolina": "NC",
    "north dakota": "ND", "ohio": "OH", "oklahoma": "OK", "oregon": "OR",
    "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC",
    "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT",
    "vermont": "VT", "virginia": "VA", "washington": "WA",
    "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
}
_STATE = dict(_STATE_NAMES)
_STATE.update({value.lower(): value for value in _STATE_NAMES.values()})

_SKIP_ADDRESS_PARTS = ("county", "township")
_CITY_PREFIX_RE = re.compile(r"^(city of|town of|village of|borough of)\s+", re.I)
_ZIP_RE = re.compile(r"\b(\d{5})(?:-\d{4})?\b")
_MONTH_RE = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|"
    r"October|November|December)\s+(\d{1,2})\b",
    re.I,
)
_DAY_INDEX = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
}
_MULTIDAY_RE = re.compile(
    r"multi(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)", re.I
)
_DAY_LEAD_RE = re.compile(
    r"^((?:(?:Mon(?:day)?|Tue(?:s(?:day)?)?|Wed(?:nes(?:day)?)?|"
    r"Thu(?:rs(?:day)?)?|Fri(?:day)?|Sat(?:urday)?|Sun(?:day)?)"
    r"[,\s/&+\-]*)+)\s*:?\s*(.+)$",
    re.I,
)
_24H_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})(?::\d{2})?$")

_CITY_COORDS_FILE = Path(__file__).with_name("city_coordinates.json")
_CITY_COORDS: dict[str, tuple[float, float]] = {}
if _CITY_COORDS_FILE.exists():
    _CITY_COORDS = {
        f"{record['state']}|{record['city'].lower()}": (
            float(record["latitude"]),
            float(record["longitude"]),
        )
        for record in json.loads(_CITY_COORDS_FILE.read_text(encoding="utf-8"))
    }
_STATE_FALLBACK_COORDS = {
    seed.state: (seed.latitude, seed.longitude)
    for seed in STATE_SEEDS
    if seed.state
}


def clean_text(node) -> str:
    if node is None:
        return ""
    return " ".join(node.get_text(" ", strip=True).split())


def split_address(raw: str | None) -> tuple[str | None, str | None, str | None, str | None]:
    """Return ``(street, city, state, postal_code)`` from a free-form US address.

    Handles the extra neighborhood/county segments that diocesan directories
    often include, e.g. ``"470, Westchester Avenue, City of Yonkers,
    Westchester County, New York, 10707, United States"``.
    """
    if not raw:
        return None, None, None, None
    parts = [part.strip() for part in raw.split(",") if part.strip()]
    if parts and parts[-1].lower() in {"united states", "usa"}:
        parts.pop()

    postal = None
    clean_parts: list[str] = []
    for part in parts:
        match = _ZIP_RE.search(part)
        if match:
            postal = match.group(1)
            remainder = _ZIP_RE.sub("", part).strip(" ,")
            if remainder:
                clean_parts.append(remainder)
        else:
            clean_parts.append(part)

    state = None
    state_index = -1
    for index in range(len(clean_parts) - 1, -1, -1):
        candidate = clean_parts[index].lower().strip()
        if candidate in _STATE:
            state = _STATE[candidate]
            state_index = index
            break

    city = None
    city_index = -1
    for index in range(state_index - 1, -1, -1):
        candidate = clean_parts[index].strip()
        lowered = candidate.lower()
        if any(skip in lowered for skip in _SKIP_ADDRESS_PARTS):
            continue
        city = _CITY_PREFIX_RE.sub("", candidate).strip() or None
        city_index = index
        break

    street = None
    street_parts = [
        part
        for part in clean_parts[: max(0, city_index)]
        if not any(skip in part.lower() for skip in _SKIP_ADDRESS_PARTS)
    ]
    if street_parts:
        if street_parts[0].isdigit() and len(street_parts) > 1:
            street = f"{street_parts[0]} {street_parts[1]}"
        else:
            street = street_parts[0]
    return street, city, state, postal


def _coords_for(city: str | None, state: str | None) -> tuple[float, float]:
    """Use an official city centroid only when the upstream omits coordinates.

    The centroids are for map placement; schedule times always come from the
    linked diocesan page. A state-seed coordinate is the final fallback.
    """
    if city:
        key = f"{state or ''}|{city.strip().lower()}"
        if key in _CITY_COORDS:
            return _CITY_COORDS[key]
    return _STATE_FALLBACK_COORDS.get(state or "", (0.0, 0.0))


def _format_24h(value: str | None) -> str:
    """Render HH:MM from schedule APIs as a normal 12-hour time string."""
    if not value:
        return ""
    match = _24H_TIME_RE.match(value.strip())
    if not match:
        return value.strip()
    hour, minute = int(match.group(1)), int(match.group(2))
    return f"{hour % 12 or 12}:{minute:02d} {'AM' if hour < 12 else 'PM'}"


def _entries_from_text(kind: str, text: str, source_url: str) -> list[dict]:
    """Parse headed schedule text such as ``Sunday: 8:00 am; 10:00 am``."""
    entries: list[dict] = []
    for line in text.splitlines():
        line = " ".join(line.split())
        if not line:
            continue
        day_label = raw = ""
        if ":" in line:
            candidate, remainder = line.split(":", 1)
            if not re.search(r"\d", candidate) and parse_days(candidate.strip()):
                day_label, raw = candidate.strip(), remainder.strip()
        if not day_label:
            match = _DAY_LEAD_RE.match(line)
            if not match:
                continue
            day_label, raw = match.group(1).strip(), match.group(2).strip()
        if not raw or not parse_days(day_label):
            continue
        split_pattern = (
            r";|,\s*(?=\d{1,2}:\d{2})|\s+and\s+(?=\d{1,2}:\d{2})|\s{2,}"
        )
        for segment in re.split(split_pattern, raw):
            segment = segment.strip(" ,;")
            if not segment:
                continue
            # "5:45-6:15 PM" is common in detail-page tables.
            match = re.match(
                r"^(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2}\s*[AP]M)$",
                segment,
                re.I,
            )
            if match:
                segment = f"{match.group(1)} {match.group(2)[-2:].upper()}-{match.group(2)}"
            entries.extend(
                build_entries(
                    kind=kind,
                    day_label=day_label,
                    raw_text=segment,
                    note=None,
                    source_url=source_url,
                )
            )
    return entries


_MODULAR_TIME_RE = re.compile(
    r"\b\d{1,2}(?::\d{2})?\s*[AP]\.?M\.?\b|\bNoon\b", re.I
)
_BARE_TIME_RE = re.compile(r"^\d{1,2}(?::\d{2})?$")
_MERIDIEM_RE = re.compile(r"^[AP]\.?M\.?$", re.I)
_DAY_START_PATTERN = (
    r"(?:(?:Last|First|Second|Third|Fourth)\s+)?"
    r"(?:Mon(?:day)?|Tue(?:sday)?|Wed(?:nesday)?|Thu(?:rsday)?|"
    r"Fri(?:day)?|Sat(?:urday)?|Sun(?:day)?)\b\.?"
)


def _break_before_days(text: str) -> str:
    """Put each day heading on its own line in run-together schedule text."""
    text = re.sub(
        rf"(?<=[.;])\s+(?={_DAY_START_PATTERN})", "\n", text, flags=re.I
    )
    text = re.sub(
        rf"(?<=[ap]\.m\.)(?={_DAY_START_PATTERN})", "\n", text, flags=re.I
    )
    return text


def _entries_from_modular_schedule(
    text: str, source_url: str, *, default_kind: str
) -> list[dict]:
    """Parse schedule modules where days and times are separate lines.

    Many parish sites render ``Sunday`` / ``8:30`` / ``AM`` as three lines and
    keep Mass, Confession and Adoration in sibling modules. The day line stays
    current until the next day line, so every time that follows is assigned
    to it. Per-line keywords (e.g. "Reconciliation") override the module kind.
    """
    lines = [" ".join(line.split()) for line in text.splitlines()]
    lines = [line for line in lines if line and line != ":"]

    merged: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if (
            _BARE_TIME_RE.match(line)
            and index + 1 < len(lines)
            and _MERIDIEM_RE.match(lines[index + 1])
        ):
            merged.append(f"{line} {lines[index + 1]}")
            index += 2
        else:
            merged.append(line)
            index += 1

    entries: list[dict] = []
    current_days: list[str] = []
    for line in merged:
        clean = line.strip(" :•-–")
        if not clean:
            continue
        days = parse_days(clean)
        if days:
            current_days = [DAY_LABELS[day] for day in days]
        if not current_days or not _MODULAR_TIME_RE.search(clean):
            continue
        kind = classify_kind(clean) or default_kind
        note = clean[:160]
        for match in _MODULAR_TIME_RE.finditer(clean):
            entries.extend(
                build_entries(
                    kind=kind,
                    day_label=current_days[0],
                    raw_text=match.group(0),
                    note=note,
                    source_url=source_url,
                    confidence=0.85,
                )
            )
            # Multi-day labels such as "Mon, Tue, Thu" need one entry per day.
            for day_label in current_days[1:]:
                entries.extend(
                    build_entries(
                        kind=kind,
                        day_label=day_label,
                        raw_text=match.group(0),
                        note=note,
                        source_url=source_url,
                        confidence=0.85,
                    )
                )
    return entries


@dataclass
class RawParish:
    external_id: str
    name: str
    address: str | None
    city: str | None
    state: str | None
    postal_code: str | None
    latitude: float
    longitude: float
    phone: str | None
    source_url: str
    website: str | None = None
    diocese: str | None = None
    # Some directories publish schedules alongside the location list; if so we
    # avoid fetching a separate page per parish.
    entries: list[dict] = field(default_factory=list)
    overrides: list[dict] = field(default_factory=list)

    @property
    def has_schedule(self) -> bool:
        return bool(self.entries) or bool(self.overrides)


@dataclass
class RawSchedules:
    website: str | None
    entries: list[dict]
    overrides: list[dict] = field(default_factory=list)


class ArchMilDirectoryAdapter:
    """Archdiocese of Milwaukee: reads ``data-*`` attributes on directory entries."""

    def __init__(self, fetcher: Fetcher, url: str) -> None:
        self.fetcher = fetcher
        self.url = url

    def fetch_parishes(self) -> list[RawParish]:
        soup = BeautifulSoup(self.fetcher.get(self.url), "html.parser")
        results: list[RawParish] = []
        for node in soup.select("div.entry[data-place-id]"):
            try:
                lat = float(node.get("data-lat", ""))
                lon = float(node.get("data-lng", ""))
            except ValueError:
                continue
            address = node.get("data-address") or None
            street, city, state, postal = split_address(address)
            results.append(
                RawParish(
                    external_id=node.get("data-place-id", ""),
                    name=node.get("data-title") or "Unknown parish",
                    address=address,
                    city=city,
                    state=state,
                    postal_code=postal,
                    latitude=lat,
                    longitude=lon,
                    phone=node.get("data-phone") or None,
                    source_url=urljoin(self.url, node.get("data-url") or ""),
                )
            )
        return results


class CssScheduleAdapter:
    """Configurable parser for parish pages built around headed schedule columns.

    This covers a surprising number of diocesan place pages: a heading names
    the sacrament, a child group names the day, and list items hold times.
    """

    def __init__(
        self,
        fetcher: Fetcher,
        url: str | None = None,
        *,
        column_selector: str = "div.service-column",
        heading_selector: str = "h3",
        group_selector: str = "div.service-day-group",
        day_selector: str = ".day-name",
        time_selector: str = "ul.service-times > li",
        note_selector: str = ".service-note",
        website_selector: str = ".place-contact",
    ) -> None:
        self.fetcher = fetcher
        self.url = url
        self.column_selector = column_selector
        self.heading_selector = heading_selector
        self.group_selector = group_selector
        self.day_selector = day_selector
        self.time_selector = time_selector
        self.note_selector = note_selector
        self.website_selector = website_selector

    def fetch_schedules(self, url: str | None = None) -> RawSchedules:
        target = url or self.url
        if not target:
            raise ValueError("A parish URL is required for this adapter")
        soup = BeautifulSoup(self.fetcher.get(target), "html.parser")
        website = None
        for contact in soup.select(self.website_selector):
            if "website" in contact.get_text(" ", strip=True).lower():
                anchor = contact.find("a", href=True)
                if anchor:
                    website = anchor["href"]
                    break

        entries: list[dict] = []
        for column in soup.select(self.column_selector):
            heading = column.select_one(self.heading_selector)
            kind = classify_kind(clean_text(heading) if heading else None)
            if not kind:
                continue
            for group in column.select(self.group_selector):
                day_label = clean_text(group.select_one(self.day_selector))
                for item in group.select(self.time_selector):
                    note_node = item.select_one(self.note_selector)
                    note = clean_text(note_node) if note_node else None
                    if note_node:
                        note_node.extract()
                    entries.extend(
                        build_entries(
                            kind=kind,
                            day_label=day_label,
                            raw_text=clean_text(item),
                            note=note,
                            source_url=target,
                        )
                    )
        return RawSchedules(website=website, entries=entries)


class ArchMilPlaceAdapter(CssScheduleAdapter):
    """ArchMil uses the default CSS schedule layout."""

    pass


class EmbeddedScheduleDirectoryAdapter:
    """Archdiocese of New York: schedules are JSON in ``data-schedule``."""

    def __init__(
        self,
        fetcher: Fetcher,
        url: str,
        *,
        item_selector: str = ".pf-item[data-lat]",
        id_attr: str = "data-id",
        lat_attr: str = "data-lat",
        lng_attr: str = "data-lng",
        name_attr: str = "data-title",
        address_attr: str = "data-address",
        city_attr: str | None = None,
        state_attr: str | None = None,
        postal_attr: str | None = None,
        schedule_attr: str = "data-schedule",
        schedule_format: str = "groups",
        url_attr: str | None = "data-url",
        phone_attr: str | None = "data-phone",
        website_attr: str | None = "data-website",
    ) -> None:
        self.fetcher = fetcher
        self.url = url
        self.item_selector = item_selector
        self.id_attr = id_attr
        self.lat_attr = lat_attr
        self.lng_attr = lng_attr
        self.name_attr = name_attr
        self.address_attr = address_attr
        self.city_attr = city_attr
        self.state_attr = state_attr
        self.postal_attr = postal_attr
        self.schedule_attr = schedule_attr
        self.schedule_format = schedule_format
        self.url_attr = url_attr
        self.phone_attr = phone_attr
        self.website_attr = website_attr

    def _entries(self, node, parish_url: str) -> list[dict]:
        try:
            payload = json.loads(node.get(self.schedule_attr) or "[]")
        except json.JSONDecodeError:
            return []

        entries: list[dict] = []
        if self.schedule_format == "rows":
            for row in payload if isinstance(payload, list) else []:
                if not isinstance(row, dict):
                    continue
                day_label = str(row.get("day") or "")
                if day_label.isdigit():
                    # DPI GIS uses PHP-style 0=Sunday .. 6=Saturday.
                    day_label = DAY_LABELS[(int(day_label) + 6) % 7]
                raw_time = str(row.get("time") or "")
                if ":" in raw_time and not re.search(r"\d\s*[ap]\.?m\.?", raw_time, re.I):
                    hour = int(raw_time.split(":", 1)[0])
                    raw_time = f"{hour % 12 or 12}:{raw_time.split(':', 1)[1][:2]} {'AM' if hour < 12 else 'PM'}"
                entries.extend(
                    build_entries(
                        kind="mass",
                        day_label=day_label,
                        raw_text=raw_time,
                        note=row.get("language") or row.get("notes") or None,
                        source_url=parish_url,
                    )
                )
            return entries

        for group in payload if isinstance(payload, list) else []:
            if not isinstance(group, dict):
                continue
            for raw_time in group.get("times") or []:
                entries.extend(
                    build_entries(
                        kind="mass",
                        day_label=str(group.get("day") or ""),
                        raw_text=str(raw_time),
                        note=None,
                        source_url=parish_url,
                    )
                )
        return entries

    def fetch_parishes(self) -> list[RawParish]:
        soup = BeautifulSoup(self.fetcher.get(self.url), "html.parser")
        results: list[RawParish] = []
        for node in soup.select(self.item_selector):
            try:
                lat = float(node.get(self.lat_attr, ""))
                lon = float(node.get(self.lng_attr, ""))
            except (TypeError, ValueError):
                continue
            address = node.get(self.address_attr) or None
            street, city, state, postal = split_address(address)
            city = node.get(self.city_attr) if self.city_attr else city
            state = node.get(self.state_attr) if self.state_attr else state
            postal = node.get(self.postal_attr) if self.postal_attr else postal
            parish_url = (
                urljoin(self.url, node.get(self.url_attr) or "")
                if self.url_attr
                else self.url
            )
            results.append(
                RawParish(
                    external_id=node.get(self.id_attr, ""),
                    name=node.get(self.name_attr) or "Unknown parish",
                    address=address,
                    city=city,
                    state=state,
                    postal_code=postal,
                    latitude=lat,
                    longitude=lon,
                    phone=node.get(self.phone_attr) if self.phone_attr else None,
                    website=node.get(self.website_attr) if self.website_attr else None,
                    source_url=parish_url,
                    entries=self._entries(node, parish_url),
                )
            )
        return results


class DpiGisDirectoryAdapter(EmbeddedScheduleDirectoryAdapter):
    """Diocese of Wilmington: DPI GIS list with escaped JSON mass times."""

    def __init__(self, fetcher: Fetcher, url: str) -> None:
        super().__init__(
            fetcher,
            url,
            item_selector="ul.dpi_gis-pois-list > li.dpi_gis-poi-list-item[data-latitude]",
            id_attr="data-id",
            lat_attr="data-latitude",
            lng_attr="data-longitude",
            name_attr="data-name",
            address_attr="data-address",
            city_attr="data-city",
            state_attr="data-statecode",
            schedule_attr="data-mass-times",
            schedule_format="rows",
            url_attr=None,
            phone_attr=None,
            website_attr=None,
        )


class EcatholicFinderAdapter:
    """Shared eCatholic "Parish Finder" platform used by many US dioceses.

    Verified against the Diocese of Tucson directory: ``li.site`` entries carry
    coordinates, and each site's info panel has separate Mass, Confession and
    Adoration sections with day/time nodes.
    """

    KIND_SELECTORS = {
        "mass": ".massTimes",
        "confession": ".confessionTimes",
        "adoration": ".adorationTimes",
    }

    def __init__(self, fetcher: Fetcher, url: str, *, state: str | None = None) -> None:
        self.fetcher = fetcher
        self.url = url
        self.state = state

    def fetch_parishes(self) -> list[RawParish]:
        soup = BeautifulSoup(self.fetcher.get(self.url), "html.parser")
        results: list[RawParish] = []
        for node in soup.select("ul#categories > li.category > ul.sites > li.site[id]"):
            try:
                lat = float(node.get("data-latitude") or 0)
                lon = float(node.get("data-longitude") or 0)
            except ValueError:
                continue

            info = node.select_one(".siteInfo") or node
            name_node = info.select_one(".title .name") or node.select_one(".name")
            address_node = info.select_one("a.address")
            address = clean_text(address_node) or None
            street, city, state, postal = split_address(address)
            # Several directories ship placeholder 0,0 coordinates. Use the
            # published city instead of dropping an otherwise valid schedule.
            if abs(lat) < 0.01 and abs(lon) < 0.01:
                lat, lon = _coords_for(city, state or self.state)
            phone_node = info.select_one(".phoneLink")
            website_node = info.select_one(".website a[href]")
            entries, overrides = self._parse_times(info)

            results.append(
                RawParish(
                    external_id=node.get("id", ""),
                    name=clean_text(name_node) or "Unknown parish",
                    address=address,
                    city=city,
                    state=state,
                    postal_code=postal,
                    latitude=lat,
                    longitude=lon,
                    phone=clean_text(phone_node) or None,
                    website=website_node["href"] if website_node else None,
                    source_url=self.url,
                    entries=entries,
                    overrides=overrides,
                )
            )
        return results

    def _parse_times(self, info) -> tuple[list[dict], list[dict]]:
        entries: list[dict] = []
        overrides: list[dict] = []
        for kind, selector in self.KIND_SELECTORS.items():
            container = info.select_one(selector)
            if not container:
                continue
            for day_node in container.select(".sacramentDay"):
                classes = _day_classes(day_node)
                if "HOLY_DAY" in classes or "HOLY_DAY_VIGIL" in classes:
                    overrides.extend(self._holy_day_overrides(day_node, kind))
                    continue
                days = _days_from_node(day_node)
                if not days:
                    continue
                for time_node in day_node.select(".sacramentTime"):
                    start_node = time_node.select_one(".startTime")
                    start = parse_time(clean_text(start_node))
                    if start is None:
                        continue
                    end_node = time_node.select_one(".endTime")
                    end = parse_time(clean_text(end_node)) if end_node else None
                    if end is not None and end <= start:
                        end += 24 * 60
                    language_node = time_node.select_one(".language")
                    language = clean_text(language_node) or None
                    note_node = time_node.select_one(".notes")
                    note = clean_text(note_node) or None
                    raw = clean_text(time_node)
                    for day in days:
                        entries.append(
                            make_entry(
                                kind=kind,
                                day=day,
                                start=start,
                                end=end,
                                language=language,
                                note=note,
                                raw_text=raw,
                                source_url=self.url,
                                confidence=0.95,
                            )
                        )
        return entries, overrides

    def _holy_day_overrides(self, day_node, kind: str) -> list[dict]:
        match = _MONTH_RE.search(clean_text(day_node))
        if not match:
            return []
        month = date.today().month  # placeholder to satisfy type checkers
        for name, number in _MONTH_NAMES.items():
            if name.lower() == match.group(1).lower():
                month = number
                break
        day = int(match.group(2))
        year = date.today().year
        try:
            target = date(year, month, day)
        except ValueError:
            return []
        if target < date.today():
            target = date(year + 1, month, day)
        overrides = []
        for time_node in day_node.select(".sacramentTime"):
            start = parse_time(clean_text(time_node.select_one(".startTime")))
            if start is None:
                continue
            end_node = time_node.select_one(".endTime")
            end = parse_time(clean_text(end_node)) if end_node else None
            note_node = time_node.select_one(".notes")
            overrides.append(
                {
                    "override_date": target.isoformat(),
                    "kind": kind,
                    "start_minutes": start,
                    "end_minutes": end,
                    "note": clean_text(note_node) or None,
                    "source_url": self.url,
                }
            )
        return overrides


_MONTH_NAMES = {
    "January": 1, "February": 2, "March": 3, "April": 4, "May": 5, "June": 6,
    "July": 7, "August": 8, "September": 9, "October": 10, "November": 11,
    "December": 12,
}


def _day_classes(day_node) -> list[str]:
    """Collect day classes from the group and its inner .day/child spans."""
    classes = list(day_node.get("class", []))
    day_label = day_node.select_one(".day")
    if day_label is not None:
        classes.extend(day_label.get("class", []))
        for child in day_label.find_all(True):
            classes.extend(child.get("class", []))
    return classes


def _days_from_node(day_node) -> list[int]:
    classes = _day_classes(day_node)
    if "SATURDAY_VIGIL" in classes:
        return [5]  # Saturday evening Mass fulfils the Sunday obligation
    if "MULTIDAY" in classes:
        found: list[int] = []
        for cls in classes:
            match = _MULTIDAY_RE.fullmatch(cls)
            if match:
                found.append(_DAY_INDEX[match.group(1).lower()])
        if not found:
            return []
        if any("addDash" in cls for cls in classes):
            return list(range(min(found), max(found) + 1))
        return sorted(set(found))
    day_label = day_node.select_one(".day")
    return parse_days(clean_text(day_label) if day_label else clean_text(day_node))


class StateSeedDirectoryAdapter:
    """Read the curated one-parish-per-state catalog without network calls."""

    def __init__(
        self,
        fetcher: Fetcher,
        url: str,
        *,
        seeds: tuple[StateSeed, ...] = STATE_SEEDS,
    ) -> None:
        self.fetcher = fetcher
        self.url = url
        self.seeds = seeds

    def fetch_parishes(self) -> list[RawParish]:
        results: list[RawParish] = []
        for seed in self.seeds:
            _street, _city, state, postal = split_address(seed.address)
            address = seed.address or None
            results.append(
                RawParish(
                    external_id=f"state-{seed.state.lower()}",
                    name=seed.name,
                    address=address,
                    city=seed.city,
                    state=seed.state or state,
                    postal_code=postal,
                    latitude=seed.latitude,
                    longitude=seed.longitude,
                    phone=None,
                    source_url=seed.source_url,
                    website=seed.source_url,
                    diocese=seed.diocese,
                )
            )
        return results


class WichitaDirectoryAdapter:
    """Diocese of Wichita: parish cards plus ``plPlaces`` coordinates."""

    _SCHEDULE_SELECTORS = (
        (".body .mass-times", "mass"),
        (".body .confession-times", "confession"),
        (".body .reconciliation-times", "confession"),
        (".body .adoration-times", "adoration"),
    )

    def __init__(self, fetcher: Fetcher, url: str) -> None:
        self.fetcher = fetcher
        self.url = url

    def fetch_parishes(self) -> list[RawParish]:
        html = self.fetcher.get(self.url)
        soup = BeautifulSoup(html, "html.parser")

        places: dict[str, dict] = {}
        match = re.search(r"var\s+plPlaces\s*=\s*(\[.*?\]);", html, re.S)
        if match:
            try:
                for place in json.loads(match.group(1)):
                    places[str(place.get("id"))] = place
            except json.JSONDecodeError:
                places = {}

        results: list[RawParish] = []
        for node in soup.select("div.info.parish-info[data-id][data-city]"):
            external_id = node.get("data-id") or ""
            place = places.get(external_id, {})
            try:
                latitude = float(place.get("lat") or 0)
                longitude = float(place.get("lng") or 0)
            except (TypeError, ValueError):
                latitude = longitude = 0.0
            city = node.get("data-city") or place.get("city") or None
            if not latitude and not longitude:
                latitude, longitude = _coords_for(city, "KS")
            name = clean_text(node.select_one(".header .name h4")) or place.get("name") or "Unknown parish"
            address = clean_text(node.select_one(".header .address")) or place.get("address") or None
            website_node = node.select_one(".website a[href]")

            entries: list[dict] = []
            for selector, kind in self._SCHEDULE_SELECTORS:
                box = node.select_one(selector)
                if not box:
                    continue
                title = clean_text(box.select_one(".title"))
                text = box.get_text("\n", strip=True)
                if title:
                    text = text.replace(title, "", 1).strip()
                entries.extend(_entries_from_text(kind, text, self.url))

            results.append(
                RawParish(
                    external_id=external_id,
                    name=name,
                    address=address,
                    city=city,
                    state="KS",
                    postal_code=None,
                    latitude=latitude,
                    longitude=longitude,
                    phone=clean_text(node.select_one(".phone-number")) or None,
                    source_url=self.url,
                    website=website_node["href"] if website_node else None,
                    entries=entries,
                )
            )
        return results


class BridgeportApiDirectoryAdapter:
    """Diocese of Bridgeport: parish list plus a first-party WordPress API."""

    API_URL = "https://www.bridgeportdiocese.org/wp-json/custom/v1/mass-times"

    def __init__(self, fetcher: Fetcher, url: str, *, limit: int | None = None) -> None:
        self.fetcher = fetcher
        self.url = url
        self.limit = limit

    def _entries(self, payload: dict, api_url: str) -> list[dict]:
        entries: list[dict] = []
        for kind, key in (
            ("mass", "mass_times"),
            ("confession", "confession"),
            ("adoration", "adoration"),
        ):
            rows = payload.get(key) or {}
            if isinstance(rows, dict):
                rows = rows.values()
            for row in rows:
                if not isinstance(row, dict):
                    continue
                day_label = str(row.get("day") or "")
                if kind == "mass":
                    raw = _format_24h(str(row.get("time") or ""))
                    note = str(row.get("language") or "") or str(row.get("notes") or "") or None
                else:
                    start = _format_24h(str(row.get("start_time") or ""))
                    end = _format_24h(str(row.get("end_time") or ""))
                    raw = f"{start} - {end}" if end else start
                    note = str(row.get("notes") or "") or None
                if not raw:
                    continue
                entries.extend(
                    build_entries(
                        kind=kind,
                        day_label=day_label,
                        raw_text=raw,
                        note=note,
                        source_url=api_url,
                        confidence=0.95,
                    )
                )
        return entries

    def fetch_parishes(self) -> list[RawParish]:
        soup = BeautifulSoup(self.fetcher.get(self.url), "html.parser")
        nodes = soup.select("a.view-mass-times[data-id]")
        results: list[RawParish] = []
        for node in nodes[: self.limit or 25]:
            external_id = node.get("data-id") or ""
            name = node.get("data-parish-name") or "Unknown parish"
            city = node.get("data-parish-town") or None
            latitude, longitude = _coords_for(city, "CT")
            api_url = f"{self.API_URL}?{urlencode({'parish_id': external_id})}"
            try:
                payload = json.loads(self.fetcher.get(api_url))
            except (FetchError, json.JSONDecodeError):
                payload = {}
            results.append(
                RawParish(
                    external_id=external_id,
                    name=name,
                    address=f"{city}, CT" if city else None,
                    city=city,
                    state="CT",
                    postal_code=None,
                    latitude=latitude,
                    longitude=longitude,
                    phone=None,
                    source_url=self.url,
                    entries=self._entries(payload, api_url),
                )
            )
        return results


class ArkansasMassTimesAdapter:
    """Diocese of Little Rock: day-tabled Mass schedule with parish links."""

    def __init__(self, fetcher: Fetcher, url: str) -> None:
        self.fetcher = fetcher
        self.url = url

    def fetch_parishes(self) -> list[RawParish]:
        soup = BeautifulSoup(self.fetcher.get(self.url), "html.parser")
        parishes: dict[str, RawParish] = {}
        for table in soup.select("table.table.table-striped"):
            heading = table.find_previous(["h2", "h3", "h4"])
            day_label = clean_text(heading)
            for row in table.select("tr"):
                cells = row.select("td")
                if len(cells) < 3:
                    continue
                link = cells[0].find("a", href=True)
                if not link:
                    continue
                href = urljoin(self.url, link["href"])
                name = clean_text(link)
                city = clean_text(cells[1]) or None
                if href not in parishes:
                    latitude, longitude = _coords_for(city, "AR")
                    parishes[href] = RawParish(
                        external_id=link["href"].strip("/").replace("/", "-"),
                        name=name,
                        address=f"{city}, AR" if city else None,
                        city=city,
                        state="AR",
                        postal_code=None,
                        latitude=latitude,
                        longitude=longitude,
                        phone=None,
                        source_url=href,
                        entries=[],
                    )
                for segment in re.split(r";", clean_text(cells[2])):
                    segment = segment.strip(" ,;")
                    if not segment:
                        continue
                    parishes[href].entries.extend(
                        build_entries(
                            kind="mass",
                            day_label=day_label,
                            raw_text=segment,
                            note=None,
                            source_url=self.url,
                        )
                    )
        return list(parishes.values())


class HonoluluLiturgyApiAdapter:
    """Diocese of Honolulu: first-party Umbraco liturgy JSON endpoint."""

    def __init__(self, fetcher: Fetcher, url: str) -> None:
        self.fetcher = fetcher
        self.url = url

    def _entries(self, item: dict, source_url: str) -> list[dict]:
        start = str(item.get("liturgyStartTime") or "").strip()
        if not start:
            return []
        end = str(item.get("liturgyEndTime") or "").strip()
        if not end and item.get("compareEndTime"):
            value = int(item["compareEndTime"])
            end = _format_24h(f"{value // 100:02d}:{value % 100:02d}")
        raw = f"{start} - {end}" if end else start
        note = " ".join(
            part
            for part in (
                str(item.get("notes") or ""),
                str(item.get("language") or ""),
                str(item.get("otherLanguage") or ""),
                str(item.get("interval") or ""),
            )
            if part.strip()
        )
        entries: list[dict] = []
        for field, day_index in (
            ("monday", 0), ("tuesday", 1), ("wednesday", 2),
            ("thursday", 3), ("friday", 4), ("saturday", 5), ("sunday", 6),
        ):
            if str(item.get(field)) != "1":
                continue
            entries.extend(
                build_entries(
                    kind="mass",
                    day_label=DAY_LABELS[day_index],
                    raw_text=raw,
                    note=note or None,
                    source_url=source_url,
                    confidence=0.95,
                )
            )
        return entries

    def fetch_parishes(self) -> list[RawParish]:
        rows = json.loads(self.fetcher.get(self.url))
        results: list[RawParish] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            try:
                latitude = float(row.get("lat") or 0)
                longitude = float(row.get("lng") or 0)
            except (TypeError, ValueError):
                continue
            city = row.get("pAddressCity") or None
            state = row.get("pAddressState") or "HI"
            if not latitude and not longitude:
                latitude, longitude = _coords_for(city, state)
            address_parts = [
                str(row.get("pAddressStreet") or "").strip(),
                str(row.get("pAddressZipCode") or "").strip(),
            ]
            address = f"{address_parts[0]}, {city}, {state} {address_parts[1]}" if city else None
            parish_url = urljoin("https://www.catholichawaii.org", str(row.get("url") or ""))
            entries: list[dict] = []
            for item in row.get("LiturgyList") or []:
                if isinstance(item, dict):
                    entries.extend(self._entries(item, parish_url))
            results.append(
                RawParish(
                    external_id=str(row.get("id") or ""),
                    name=str(row.get("name") or "Unknown parish"),
                    address=address,
                    city=city,
                    state=state,
                    postal_code=str(row.get("pAddressZipCode") or "") or None,
                    latitude=latitude,
                    longitude=longitude,
                    phone=row.get("phoneNumber") or None,
                    source_url=parish_url,
                    website=row.get("webAddress") or None,
                    entries=entries,
                )
            )
        return results


class SavannahDirectoryAdapter:
    """Diocese of Savannah: FS4 directory cards with schedule text in data-search."""

    def __init__(self, fetcher: Fetcher, url: str, *, limit: int | None = None) -> None:
        self.fetcher = fetcher
        self.url = url
        self.limit = limit

    def fetch_parishes(self) -> list[RawParish]:
        soup = BeautifulSoup(self.fetcher.get(self.url), "html.parser")
        nodes = soup.select("div[class*='fs-load-more-item'][data-search]")
        results: list[RawParish] = []
        for node in nodes[: self.limit or 25]:
            link = node.select_one("a[href]")
            if not link:
                continue
            parish_url = urljoin(self.url, link["href"])
            search = node.get("data-search") or ""
            name = clean_text(node.select_one("h3")) or search.split(" ", 3)[0]
            city = clean_text(node.select_one(".el-meta")) or None
            street = clean_text(node.select_one(".fs-grid-text-1")).rstrip(" ,")
            zip_match = _ZIP_RE.search(search)
            postal = zip_match.group(1) if zip_match else None
            address = (
                f"{street}, {city}, GA {postal}" if street and city
                else (f"{city}, GA" if city else None)
            )

            latitude = longitude = 0.0
            try:
                detail = self.fetcher.get(parish_url)
                lat_match = re.search(r'"lat"\s*:\s*"?(-?\d+\.\d+)', detail)
                lng_match = re.search(r'"lng"\s*:\s*"?(-?\d+\.\d+)', detail)
                if lat_match and lng_match:
                    latitude, longitude = float(lat_match.group(1)), float(lng_match.group(1))
            except FetchError:
                pass
            if not latitude and not longitude:
                latitude, longitude = _coords_for(city, "GA")

            entries: list[dict] = []
            if "Sunday Mass Schedule:" in search:
                schedule_text = search.split("Sunday Mass Schedule:", 1)[1]
                entries = _entries_from_text(
                    "mass", schedule_text.replace(" | ", "\n"), self.url
                )
            results.append(
                RawParish(
                    external_id=link["href"].strip("/").split("/")[-1],
                    name=name,
                    address=address,
                    city=city,
                    state="GA",
                    postal_code=postal,
                    latitude=latitude,
                    longitude=longitude,
                    phone=None,
                    source_url=parish_url,
                    entries=entries,
                )
            )
        return results


class LexingtonW2gmAdapter:
    """Diocese of Lexington: W2GM cards plus admin-ajax schedule dialogs."""

    AJAX_URL = "https://cdlex.org/wp-admin/admin-ajax.php"
    FIELD_KINDS = ((10, "mass"), (11, "confession"), (12, "adoration"))

    def __init__(self, fetcher: Fetcher, url: str, *, limit: int | None = None) -> None:
        self.fetcher = fetcher
        self.url = url
        self.limit = limit

    def fetch_parishes(self) -> list[RawParish]:
        html = self.fetcher.get(self.url)
        soup = BeautifulSoup(html, "html.parser")
        markers: dict[str, tuple[str, float, float]] = {}
        for match in re.finditer(
            r"w2gm_map_markers_attrs\([^,]+,\s*eval\(\[\[\"(\d+)\",(\d+),"
            r"\"(-?\d+\.\d+)\",\"(-?\d+\.\d+)\"",
            html,
        ):
            markers[match.group(1)] = (
                match.group(2), float(match.group(3)), float(match.group(4))
            )

        results: list[RawParish] = []
        nodes = soup.select("article.w2gm-listing-location[id^='post-'][data-location-id]")
        for node in nodes[: self.limit or 25]:
            location_id = node.get("data-location-id") or ""
            # Only the first listing gets a server-rendered map marker; every
            # card carries its own listing ID in the "Read more" handler.
            marker = markers.get(location_id)
            _, latitude, longitude = marker or ("", 0.0, 0.0)
            match = re.search(r"w2gm_show_listing\((\d+)", str(node))
            listing_id = match.group(1) if match else ""
            address = clean_text(node.select_one("address"))
            street, city, state, postal = split_address(address)
            if not latitude and not longitude:
                latitude, longitude = _coords_for(city, "KY")
            name = clean_text(node.select_one("h2")) or "Unknown parish"
            website_node = node.select_one(".w2gm-map-listing-field-website a[href]")

            entries: list[dict] = []
            if listing_id:
                try:
                    payload = json.loads(
                        self.fetcher.post(
                            self.AJAX_URL,
                            {
                                "action": "w2gm_listing_dialog",
                                "listing_id": listing_id,
                            },
                        )
                    )
                    detail = BeautifulSoup(payload.get("listing_html") or "", "html.parser")
                    for number, kind in self.FIELD_KINDS:
                        block = detail.select_one(
                            f".w2gm-field-output-block-{number} .w2gm-field-content"
                        )
                        if block:
                            entries.extend(
                                _entries_from_text(
                                    kind, block.get_text("\n", strip=True), self.url
                                )
                            )
                except (FetchError, json.JSONDecodeError):
                    pass

            results.append(
                RawParish(
                    external_id=location_id,
                    name=name,
                    address=address or None,
                    city=city or None,
                    state=state or "KY",
                    postal_code=postal,
                    latitude=latitude,
                    longitude=longitude,
                    phone=clean_text(node.select_one(".w2gm-map-listing-field-phone")) or None,
                    source_url=self.url,
                    website=website_node["href"] if website_node else None,
                    entries=entries,
                )
            )
        return results


class ManchesterDirectoryAdapter:
    """Diocese of Manchester: crawlable church list plus service detail pages."""

    def __init__(self, fetcher: Fetcher, url: str, *, limit: int | None = None) -> None:
        self.fetcher = fetcher
        self.url = url
        self.limit = limit

    @staticmethod
    def _entries_from_detail(soup: BeautifulSoup, url: str) -> list[dict]:
        root = soup.select_one(".directory-detail")
        if not root:
            return []
        entries: list[dict] = []
        for block in root.select("div.service-listing"):
            heading = block.select_one("h3")
            kind = classify_kind(clean_text(heading))
            if not kind:
                continue
            for row in block.select("div.service"):
                day = clean_text(row.select_one(".day span")) or clean_text(
                    row.select_one(".day")
                )
                details = row.select_one(".details")
                if not day or not details:
                    continue
                note = clean_text(details.select_one("em"))
                raw = details.get_text(" ", strip=True)
                if note:
                    raw = raw.replace(note, "").strip()
                if not raw:
                    continue
                entries.extend(
                    build_entries(
                        kind=kind,
                        day_label=day,
                        raw_text=raw,
                        note=note or None,
                        source_url=url,
                    )
                )
        for paragraph in root.select("p"):
            label_node = paragraph.select_one("strong")
            label = clean_text(label_node)
            if not label or "Adoration" not in label:
                continue
            value = paragraph.get_text(" ", strip=True).replace(label, "", 1).strip()
            if not value or "Not Available" in value:
                continue
            entries.extend(_entries_from_text("adoration", value, url))
        return entries

    def fetch_parishes(self) -> list[RawParish]:
        soup = BeautifulSoup(self.fetcher.get(self.url), "html.parser")
        results: list[RawParish] = []
        for item in soup.select("ul.directory-listing > li.listing.church"):
            link = item.select_one("a.title[href^='/churchsearch/view/']")
            if not link:
                continue
            detail_url = urljoin("https://directory.catholicnh.org", link["href"])
            try:
                detail = BeautifulSoup(self.fetcher.get(detail_url), "html.parser")
            except FetchError:
                continue
            root = detail.select_one(".directory-detail") or detail
            name = clean_text(root.select_one("h2")) or clean_text(link)
            address = clean_text(root.select_one("p.address")) or clean_text(
                item.select_one("p.address")
            )
            street, city, state, postal = split_address(address)
            latitude, longitude = _coords_for(city, "NH")
            identifier = re.search(r"/view/(\d+)", link["href"])
            results.append(
                RawParish(
                    external_id=identifier.group(1) if identifier else link["href"],
                    name=name,
                    address=address or None,
                    city=city,
                    state=state or "NH",
                    postal_code=postal,
                    latitude=latitude,
                    longitude=longitude,
                    phone=None,
                    source_url=detail_url,
                    entries=self._entries_from_detail(detail, detail_url),
                )
            )
            if len(results) >= (self.limit or 25):
                break
        return results


class CharlestonParishSitemapAdapter:
    """Diocese of Charleston: official parish sitemap and detail-page schedules."""

    SITEMAP = "https://directory.charlestondiocese.org/wp-sitemap-posts-parish-1.xml"
    DIRECTORY = "https://directory.charlestondiocese.org/directories/parish-directory/"
    REST = "https://directory.charlestondiocese.org/wp-json/wp/v2/parish"

    def __init__(self, fetcher: Fetcher, url: str, *, limit: int | None = None) -> None:
        self.fetcher = fetcher
        self.url = url
        self.limit = limit

    def _coordinates(self) -> dict[str, tuple[float, float]]:
        try:
            html = self.fetcher.get(self.DIRECTORY)
            match = re.search(r"window\.FWP_JSON\s*=\s*(\{.*?\});", html, re.S)
            if not match:
                return {}
            payload = json.loads(match.group(1))
            locations = (
                payload.get("preload_data", {})
                .get("settings", {})
                .get("map", {})
                .get("locations")
                or []
            )
            slug_by_id: dict[str, str] = {}
            for page in (1, 2):
                try:
                    rows = json.loads(
                        self.fetcher.get(f"{self.REST}?per_page=100&page={page}")
                    )
                except (FetchError, json.JSONDecodeError):
                    continue
                if isinstance(rows, list):
                    for row in rows:
                        if isinstance(row, dict) and row.get("id") and row.get("slug"):
                            slug_by_id[str(row["id"])] = str(row["slug"])
            coords: dict[str, tuple[float, float]] = {}
            for location in locations:
                slug = slug_by_id.get(str(location.get("post_id")))
                position = location.get("position") or {}
                try:
                    latitude = float(position.get("lat") or 0)
                    longitude = float(position.get("lng") or 0)
                except (TypeError, ValueError):
                    continue
                if slug and (latitude or longitude):
                    coords[slug] = (latitude, longitude)
            return coords
        except (FetchError, json.JSONDecodeError, AttributeError):
            return {}

    def fetch_parishes(self) -> list[RawParish]:
        try:
            xml = self.fetcher.get(self.SITEMAP)
        except FetchError:
            xml = ""
        urls = [url for url in re.findall(r"<loc>([^<]+)</loc>", xml) if "/parish/" in url]
        coords_by_slug = self._coordinates()
        results: list[RawParish] = []
        for url in urls[: self.limit or 25]:
            try:
                soup = BeautifulSoup(self.fetcher.get(url), "html.parser")
            except FetchError:
                continue
            slug = url.rstrip("/").split("/")[-1]
            name = clean_text(soup.select_one("h1")) or slug.replace("-", " ").title()
            address = ", ".join(
                clean_text(soup.select_one(selector))
                for selector in (
                    "[itemprop='streetAddress']",
                    "[itemprop='addressLocality']",
                    "[itemprop='addressRegion']",
                    "[itemprop='postalCode']",
                )
            ).strip(", ")
            street, city, state, postal = split_address(address)
            latitude, longitude = coords_by_slug.get(slug, (0.0, 0.0))
            if not latitude and not longitude:
                latitude, longitude = _coords_for(city, "SC")

            entries: list[dict] = []
            for selector, default_kind in (
                ("div#mass-times ul li", "mass"),
                ("div#confession-times ul li", "confession"),
            ):
                for node in soup.select(selector):
                    text = node.get_text("\n", strip=True)
                    kind = "adoration" if "adoration" in text.lower() else default_kind
                    entries.extend(_entries_from_text(kind, text, url))
            results.append(
                RawParish(
                    external_id=slug,
                    name=name,
                    address=address or None,
                    city=city,
                    state=state or "SC",
                    postal_code=postal,
                    latitude=latitude,
                    longitude=longitude,
                    phone=None,
                    source_url=url,
                    website=url,
                    entries=entries,
                )
            )
        return results


class ArlingtonGmwAdapter:
    """Diocese of Arlington: GeoMyWP form AJAX results with embedded schedules."""

    AJAX_URL = "https://www.arlingtondiocese.org/wp-admin/admin-ajax.php"
    FORM_VALUES = (
        "address%5B%5D=&distance=&units=imperial&post%5B%5D=parish&"
        "tax%5Bmass-time%5D%5B%5D=0&page=1&per_page=100&lat=&lng=&"
        "swlatlng=&nelatlng=&country=&form=2&action=fs"
    )
    LANGUAGE_CODES = {
        "en": "English", "es": "Español", "vi": "Vietnamese", "ko": "Korean",
    }

    def __init__(self, fetcher: Fetcher, url: str, *, limit: int | None = None) -> None:
        self.fetcher = fetcher
        self.url = url
        self.limit = limit

    def fetch_parishes(self) -> list[RawParish]:
        payload = json.loads(
            self.fetcher.post(
                self.AJAX_URL,
                {
                    "action": "gmw_form_ajax_submission",
                    "form_submitted": "true",
                    "form_values": self.FORM_VALUES,
                    "filters": "",
                    "page": "1",
                    "form_id": "2",
                    "per_page_triggered": "1",
                },
            )
        )
        rows = payload.get("results") or []
        soup = BeautifulSoup(payload.get("html_results") or "", "html.parser")
        items = soup.select("div.gmw-single-item")
        results: list[RawParish] = []
        for index, item in enumerate(items[: self.limit or 25]):
            row = rows[index] if index < len(rows) else {}
            name = clean_text(item.select_one("h4.gmw-title")) or str(
                row.get("post_title") or "Unknown parish"
            )
            address = clean_text(item.select_one(".gmw-address")) or str(
                row.get("address") or ""
            )
            street, city, state, postal = split_address(address)
            try:
                latitude = float(row.get("lat") or row.get("latitude") or 0)
                longitude = float(row.get("lng") or row.get("longitude") or 0)
            except (TypeError, ValueError):
                latitude = longitude = 0.0
            if not latitude and not longitude:
                latitude, longitude = _coords_for(city, "VA")
            source_url = str(row.get("guid") or self.url)
            entries: list[dict] = []
            for selector, kind in (
                ("div.gmw-mass-time", "mass"),
                ("div.gmw-confessions", "confession"),
            ):
                for block in item.select(selector):
                    for day_node in block.select("p.gmw-day"):
                        day = clean_text(day_node.select_one("b.day"))
                        if not day:
                            continue
                        language_node = day_node.select_one("b[class*='language-']")
                        code = ""
                        if language_node:
                            for class_name in language_node.get("class") or []:
                                if class_name.startswith("language-"):
                                    code = class_name.split("-", 1)[1]
                                    break
                        language = self.LANGUAGE_CODES.get(code, code or None)
                        for time_node in day_node.select("span.time"):
                            raw = clean_text(time_node)
                            if not raw:
                                continue
                            note = clean_text(time_node.parent).replace(raw, "").strip()
                            entries.extend(
                                build_entries(
                                    kind=kind,
                                    day_label=day,
                                    raw_text=raw.rstrip(","),
                                    note=note or None,
                                    language=language,
                                    source_url=source_url,
                                )
                            )
            results.append(
                RawParish(
                    external_id=str(
                        row.get("post_name")
                        or row.get("ID")
                        or re.sub(r"\W+", "-", name.lower()).strip("-")
                    ),
                    name=name,
                    address=address or None,
                    city=city,
                    state=state or "VA",
                    postal_code=postal or str(row.get("postcode") or "") or None,
                    latitude=latitude,
                    longitude=longitude,
                    phone=None,
                    source_url=source_url,
                    website=source_url,
                    entries=entries,
                )
            )
        return results


class SeattleAosFinderAdapter:
    """Archdiocese of Seattle: official aosFinder REST list plus parish pages."""

    API_URL = "https://archseattle.org/wp-json/aosFinder/v1/finder"
    DETAIL_URL = "https://archseattle.org/parish/{slug}/"

    def __init__(self, fetcher: Fetcher, url: str, *, limit: int | None = None) -> None:
        self.fetcher = fetcher
        self.url = url
        self.limit = limit

    def fetch_parishes(self) -> list[RawParish]:
        payload = json.loads(
            self.fetcher.post(
                self.API_URL,
                {
                    "_Request": "findParish",
                    "_Filter": json.dumps({"app": "aosFinder"}),
                },
            )
        )
        rows = payload if isinstance(payload, list) else []
        results: list[RawParish] = []
        for row in rows[: self.limit or 25]:
            slug = str(row.get("Parish_Slug") or "").strip()
            if not slug:
                continue
            detail_url = self.DETAIL_URL.format(slug=slug)
            try:
                soup = BeautifulSoup(self.fetcher.get(detail_url), "html.parser")
            except FetchError:
                continue
            entries: list[dict] = []
            for block in soup.select(".finderParishLiturgies .liturgy-item"):
                heading = block.select_one("h5")
                kind = classify_kind(clean_text(heading))
                if not kind:
                    continue
                for node in block.select("p.mb-1"):
                    line = " ".join(node.get_text(" ", strip=True).split()).lstrip("- ").strip()
                    entries.extend(_entries_from_text(kind, line, detail_url))
            try:
                latitude = float(row.get("Parish_Lat") or 0)
                longitude = float(row.get("Parish_Lng") or 0)
            except (TypeError, ValueError):
                latitude = longitude = 0.0
            address_text = re.sub(
                r"<br\s*/?>", ", ", str(row.get("Parish_Address") or ""), flags=re.I
            )
            street, city, state, postal = split_address(address_text)
            if not latitude and not longitude:
                latitude, longitude = _coords_for(city, "WA")
            results.append(
                RawParish(
                    external_id=str(row.get("Parish_Id") or slug),
                    name=str(row.get("Parish_DisplayName") or row.get("Parish_Name") or slug),
                    address=address_text or None,
                    city=city,
                    state=state or "WA",
                    postal_code=postal,
                    latitude=latitude,
                    longitude=longitude,
                    phone=row.get("Parish_Phone") or None,
                    source_url=detail_url,
                    website=detail_url,
                    entries=entries,
                )
            )
        return results


class BurlingtonSitemapAdapter:
    """Diocese of Burlington: official church sitemap and service tables."""

    SITEMAP = "https://www.vermontcatholic.org/church-sitemap.xml"

    def __init__(self, fetcher: Fetcher, url: str, *, limit: int | None = None) -> None:
        self.fetcher = fetcher
        self.url = url
        self.limit = limit

    def fetch_parishes(self) -> list[RawParish]:
        try:
            xml = self.fetcher.get(self.SITEMAP)
        except FetchError:
            xml = ""
        urls = [
            url for url in re.findall(r"<loc>([^<]+)</loc>", xml)
            if re.search(r"/church/[^/]+/?$", url)
        ]
        results: list[RawParish] = []
        for url in urls[: self.limit or 25]:
            try:
                soup = BeautifulSoup(self.fetcher.get(url), "html.parser")
            except FetchError:
                continue
            root = soup.select_one("div.service-hours-list")
            entries: list[dict] = []
            if root:
                for block in root.select("div.service-hours-single"):
                    heading = block.select_one("h3")
                    kind = classify_kind(clean_text(heading))
                    if not kind:
                        continue
                    for row in block.select("tr.day"):
                        day = clean_text(row.select_one("td.day-label"))
                        if not day:
                            continue
                        for time_node in row.select("td.day-hours span.service"):
                            raw = clean_text(time_node)
                            if not raw:
                                continue
                            entries.extend(
                                build_entries(
                                    kind=kind,
                                    day_label=day,
                                    raw_text=raw,
                                    note=clean_text(block.select_one(".notes")) or None,
                                    source_url=url,
                                )
                            )
            address_node = soup.select_one("p.address, address, [itemprop='streetAddress']")
            address = clean_text(address_node)
            if not address:
                for node in soup.select("p"):
                    text = clean_text(node)
                    if re.search(r"\bVT\s+\d{5}\b", text):
                        address = re.sub(r"^PO Box\s+\d+\s+", "", text, flags=re.I)
                        break
            street, city, state, postal = split_address(address)
            latitude, longitude = _coords_for(city, "VT")
            results.append(
                RawParish(
                    external_id=url.rstrip("/").split("/")[-1],
                    name=clean_text(soup.select_one("h1")) or url.rstrip("/").split("/")[-1],
                    address=address or None,
                    city=city,
                    state=state or "VT",
                    postal_code=postal,
                    latitude=latitude,
                    longitude=longitude,
                    phone=None,
                    source_url=url,
                    website=url,
                    entries=entries,
                )
            )
        return results


class ChicagoPoloniaMassTimesAdapter:
    """Archdiocese of Chicago Polish Mass table (official archchicago.org)."""

    def __init__(self, fetcher: Fetcher, url: str, *, limit: int | None = None) -> None:
        self.fetcher = fetcher
        self.url = url
        self.limit = limit

    @staticmethod
    def _address(address: str) -> tuple[str | None, str | None, str | None]:
        # Directory rows look like "110 Lincoln Ave. Round Lake, IL 60073 847...".
        # Split at the street suffix so the city keeps all of its words.
        match = re.match(
            r"^(.+?\b(?:Ave|Avenue|St|Street|Ln|Lane|Rd|Road|Blvd|Boulevard|"
            r"Dr|Drive|Ct|Court|Way|Pkwy|Parkway)\.?)"
            r"\s+(.+?),\s*([A-Z]{2})\s*(\d{5})",
            address,
            re.I,
        )
        if match:
            return match.group(1).strip(), match.group(2).strip(), match.group(4)
        street, city, state, postal = split_address(address)
        return street or address or None, city, postal

    def fetch_parishes(self) -> list[RawParish]:
        soup = BeautifulSoup(self.fetcher.get(self.url), "html.parser")
        results: list[RawParish] = []
        for row in soup.select("table#pol tr")[1:]:
            cells = row.select("td")
            if len(cells) < 3:
                continue
            name = clean_text(cells[0])
            if not name:
                continue
            address_text = clean_text(cells[1])
            street, city, postal = self._address(address_text)
            schedule = _break_before_days(cells[2].get_text("\n", strip=True))
            schedule = re.sub(
                r"\b(?:Last|First|Second|Third|Fourth)\s+"
                r"(?:Sunday|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday)\b"
                r"(?:\s+of\s+the\s+month)?",
                lambda match: match.group(0).split()[-1],
                schedule,
                flags=re.I,
            )
            entries = _entries_from_text("mass", schedule, self.url)
            if len(results) >= (self.limit or 25):
                break
            latitude, longitude = _coords_for(city, "IL")
            results.append(
                RawParish(
                    external_id=re.sub(r"\W+", "-", name.lower()).strip("-"),
                    name=name,
                    address=address_text or None,
                    city=city,
                    state="IL",
                    postal_code=postal,
                    latitude=latitude,
                    longitude=longitude,
                    phone=None,
                    source_url=self.url,
                    entries=entries,
                )
            )
        return results


class ArchStlMassTimesAdapter:
    """Archdiocese of St. Louis: embedded official mass-times result JSON."""

    BASE_URL = "https://www.archstl.org/join-us/mass-times/"
    QUERY = (
        "?find=mass-times&type={kind_id}&day=&location="
        "&lat=38.6270025&lng=-90.19940419&search=Search"
    )
    KINDS = ((1, "mass"), (2, "confession"), (3, "adoration"))

    def __init__(self, fetcher: Fetcher, url: str, *, limit: int | None = None) -> None:
        self.fetcher = fetcher
        self.url = url
        self.limit = limit

    def _rows(self, kind_id: int) -> list[dict]:
        html = self.fetcher.get(self.BASE_URL + self.QUERY.format(kind_id=kind_id))
        match = re.search(r"var results\s*=\s*(\[.*?\]);\s*\n", html, re.S)
        if not match:
            return []
        try:
            payload = json.loads(match.group(1))
        except json.JSONDecodeError:
            return []
        return payload if isinstance(payload, list) else []

    def fetch_parishes(self) -> list[RawParish]:
        parishes: dict[str, RawParish] = {}
        for kind_id, kind in self.KINDS:
            for row in self._rows(kind_id):
                url = str(row.get("url") or "").strip()
                if not url:
                    continue
                if url not in parishes:
                    address_parts = row.get("address_parts") or []
                    address = ", ".join(str(part).strip() for part in address_parts)
                    street, city, state, postal = split_address(address)
                    try:
                        latitude = float(row.get("latitude") or 0)
                        longitude = float(row.get("longitude") or 0)
                    except (TypeError, ValueError):
                        latitude = longitude = 0.0
                    if not latitude and not longitude:
                        latitude, longitude = _coords_for(city, "MO")
                    parishes[url] = RawParish(
                        external_id=url.rstrip("/").split("/")[-1],
                        name=str(row.get("parish_name") or "Unknown parish"),
                        address=address or None,
                        city=city,
                        state=state or "MO",
                        postal_code=postal,
                        latitude=latitude,
                        longitude=longitude,
                        phone=None,
                        source_url=url,
                        website=url,
                    )
                parish = parishes[url]
                for day, times in (row.get("mass_times") or {}).items():
                    if not isinstance(times, list):
                        continue
                    for item in times:
                        if not isinstance(item, dict):
                            continue
                        start = str(item.get("start_time") or "").strip()
                        if not start:
                            continue
                        end = str(item.get("end_time") or "").strip()
                        note = " ".join(
                            str(item.get(field) or "").strip()
                            for field in ("language", "location")
                        )
                        if end:
                            note = f"{note} until {end}".strip()
                        parish.entries.extend(
                            build_entries(
                                kind=kind,
                                day_label=day,
                                raw_text=start,
                                note=note or None,
                                source_url=url,
                                confidence=0.95,
                            )
                        )
        results = list(parishes.values())
        if self.limit:
            results = results[: self.limit]
        return results


class RaleighServicesAdapter:
    """Diocese of Raleigh: paginated Drupal service tables."""

    def __init__(self, fetcher: Fetcher, url: str, *, limit: int | None = None) -> None:
        self.fetcher = fetcher
        self.url = url
        self.limit = limit

    @staticmethod
    def _kind(caption: str | None) -> str | None:
        if not caption:
            return None
        return classify_kind(caption)

    def fetch_parishes(self) -> list[RawParish]:
        parishes: dict[str, RawParish] = {}
        first = BeautifulSoup(self.fetcher.get(self.url), "html.parser")
        last_link = first.select_one(".pager__item--last a[href*='page=']")
        last_match = re.search(r"page=(\d+)", last_link["href"]) if last_link else None
        last_page = min(int(last_match.group(1)) if last_match else 0, 50)

        for page in range(last_page + 1):
            page_url = f"{self.url.split('?')[0]}?page={page}"
            soup = first if page == 0 else BeautifulSoup(
                self.fetcher.get(page_url), "html.parser"
            )
            for group in soup.select(".view-services .view-grouping"):
                link = group.select_one(
                    ".view-grouping-header a[href^='/parish/']"
                )
                if not link:
                    continue
                parish_url = urljoin(page_url, link["href"])
                if parish_url not in parishes:
                    latitude, longitude = _coords_for(None, "NC")
                    parishes[parish_url] = RawParish(
                        external_id=link["href"].rstrip("/").split("/")[-1],
                        name=clean_text(link),
                        address=None,
                        city=None,
                        state="NC",
                        postal_code=None,
                        latitude=latitude,
                        longitude=longitude,
                        phone=None,
                        source_url=page_url,
                        website=parish_url,
                    )
                parish = parishes[parish_url]
                for table in group.select("table.views-table"):
                    caption = table.select_one("caption")
                    kind = self._kind(clean_text(caption))
                    if not kind:
                        continue
                    for row in table.select("tbody tr"):
                        day_node = row.select_one(".views-field-field-day-of-week")
                        time_node = row.select_one(".views-field-field-start-time")
                        day = clean_text(day_node)
                        time = clean_text(time_node)
                        if not day or not time:
                            continue
                        comment = clean_text(
                            row.select_one(".views-field-field-comment")
                        )
                        language = clean_text(
                            row.select_one(".views-field-field-language")
                        )
                        note = " — ".join(
                            part for part in (language, comment) if part
                        )
                        parish.entries.extend(
                            build_entries(
                                kind=kind,
                                day_label=day,
                                raw_text=time,
                                note=note or None,
                                source_url=page_url,
                            )
                        )
        results = list(parishes.values())
        if self.limit:
            results = results[: self.limit]
        return results


class WheelingCharlestonMassTimesAdapter:
    """Diocese of Wheeling-Charleston: accordion panels on one official page."""

    def __init__(self, fetcher: Fetcher, url: str, *, limit: int | None = None) -> None:
        self.fetcher = fetcher
        self.url = url
        self.limit = limit

    def fetch_parishes(self) -> list[RawParish]:
        soup = BeautifulSoup(self.fetcher.get(self.url), "html.parser")
        results: list[RawParish] = []
        for panel in soup.select("div.fusion-panel.panel-default"):
            title = clean_text(panel.select_one(".panel-title"))
            body_node = panel.select_one(".panel-collapse .panel-body")
            if not title or not body_node:
                continue
            body = _break_before_days(body_node.get_text("\n", strip=True))
            entries = _entries_from_modular_schedule(
                body, self.url, default_kind="mass"
            )
            if not entries:
                continue
            city = title.split(",")[-1].strip() if "," in title else None
            address_node = body_node.select_one("address")
            address = clean_text(address_node)
            if not address:
                lines = body.splitlines()
                address_lines: list[str] = []
                for index, line in enumerate(lines):
                    if line.strip().lower() == "address":
                        address_lines = lines[index + 1:index + 4]
                        break
                address = ", ".join(
                    part for part in address_lines if part.strip()
                ) or None
            street, parsed_city, state, postal = split_address(address)
            city = parsed_city or city
            latitude, longitude = _coords_for(city, "WV")
            results.append(
                RawParish(
                    external_id=re.sub(r"\W+", "-", title.lower()).strip("-"),
                    name=title,
                    address=address or None,
                    city=city,
                    state=state or "WV",
                    postal_code=postal,
                    latitude=latitude,
                    longitude=longitude,
                    phone=None,
                    source_url=self.url,
                    entries=entries,
                )
            )
            if len(results) >= (self.limit or 25):
                break
        return results


class BoiseParishWebsiteAdapter:
    """Diocese of Boise directory with schedules on linked official parish sites."""

    _SELECTORS = (
        "[class*='TimesModule']",
        "[class*='times-module']",
        "[class*='schedule']",
        "[class*='Schedule']",
        "section",
        "article",
    )

    def __init__(self, fetcher: Fetcher, url: str, *, limit: int | None = None) -> None:
        self.fetcher = fetcher
        self.url = url
        self.limit = limit

    @staticmethod
    def _field(text: str, label: str, next_label: str | None = None) -> str:
        pattern = (
            rf"\b{label}:\s*(.*?)(?=\s+{next_label}:|$)"
            if next_label
            else rf"\b{label}:\s*(.*)$"
        )
        match = re.search(pattern, text, re.I)
        return " ".join(match.group(1).split()) if match else ""

    @staticmethod
    def _normalize_site(value: str) -> str | None:
        value = value.strip().rstrip(".,;")
        if not value:
            return None
        if not value.startswith(("http://", "https://")):
            value = "https://" + value.lstrip("/")
        return value

    def _schedule_pages(self, site_url: str, soup: BeautifulSoup) -> list[str]:
        pages = [site_url]
        seen = {site_url}
        for link in soup.select("a[href]"):
            href = link.get("href") or ""
            label = link.get_text(" ", strip=True)
            if not re.search(
                r"mass[-_ ]?time|confession|adoration|schedule", f"{href} {label}", re.I
            ):
                continue
            page_url = urljoin(site_url, href)
            if page_url in seen:
                continue
            seen.add(page_url)
            pages.append(page_url)
            if len(pages) >= 5:
                break
        return pages

    def _entries_for_site(self, site_url: str) -> list[dict]:
        entries: list[dict] = []
        seen: set[str] = set()
        try:
            homepage = self.fetcher.get(site_url)
        except FetchError:
            return entries
        soup = BeautifulSoup(homepage, "html.parser")
        for page_url in self._schedule_pages(site_url, soup):
            if page_url != site_url:
                try:
                    page_html = self.fetcher.get(page_url)
                except FetchError:
                    continue
                page_soup = BeautifulSoup(page_html, "html.parser")
            else:
                page_soup = soup

            for node in page_soup.select(", ".join(self._SELECTORS)):
                node_text = node.get_text("\n", strip=True)
                if len(node_text) > 5000 or not re.search(
                    r"\d{1,2}:\d{2}\s*[AP]?M?", node_text, re.I
                ):
                    continue
                classes = " ".join(node.get("class") or [])
                label = classify_kind(classes)
                if not label:
                    heading = node.find(["h1", "h2", "h3", "h4"])
                    heading_text = clean_text(heading) if heading else node_text[:120]
                    label = classify_kind(heading_text)
                if not label:
                    continue
                for entry in _entries_from_modular_schedule(
                    node_text, page_url, default_kind=label
                ):
                    fingerprint = (entry["fingerprint"], entry["kind"])
                    if fingerprint in seen:
                        continue
                    seen.add(fingerprint)
                    entries.append(entry)
        return entries

    def fetch_parishes(self) -> list[RawParish]:
        soup = BeautifulSoup(self.fetcher.get(self.url), "html.parser")
        results: list[RawParish] = []
        nodes = soup.select("div[role='listitem'] > div.wixui-repeater__item")
        for node in nodes[: self.limit or 25]:
            name_node = node.select_one("h4")
            if not name_node:
                continue
            text = " ".join(node.get_text(" ", strip=True).split())
            name = clean_text(name_node)
            city = self._field(text, "CITY", "PRIEST") or None
            address = self._field(text, "ADDRESS", "MAIL") or None
            phone = self._field(text, "PHONE", "MAP") or None
            site = self._normalize_site(self._field(text, "WEBSITE"))
            latitude, longitude = _coords_for(city, "ID")
            entries = self._entries_for_site(site) if site else []
            results.append(
                RawParish(
                    external_id=f"{city or 'unknown'}-{name}".lower()
                    .replace("'", "")
                    .replace(".", "")
                    .replace(" ", "-"),
                    name=name,
                    address=address,
                    city=city,
                    state="ID",
                    postal_code=None,
                    latitude=latitude,
                    longitude=longitude,
                    phone=phone,
                    source_url=site or self.url,
                    website=site,
                    entries=entries,
                )
            )
        return results


_SHARED_MERIDIEM_RANGE_RE = re.compile(
    r"^(\d{1,2}(?::\d{2})?)(?:\s*-\s*(\d{1,2}(?::\d{2})?))?\s*"
    r"([AP])\.?M\.?$",
    re.I,
)


def _normalize_time_token(value: str) -> str:
    """Give both ends of a shared-meridiem range the same a.m./p.m. suffix."""
    value = value.strip()
    match = _SHARED_MERIDIEM_RANGE_RE.match(value)
    if not match:
        return value
    start, end, meridiem = match.group(1), match.group(2), match.group(3).upper()
    start = start if ":" in start else f"{start}:00"
    end = end or start
    end = end if ":" in end else f"{end}:00"
    return f"{start} {meridiem}.M. - {end} {meridiem}.M."


def _alias(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


class SiouxFallsPastorateAdapter:
    """Diocese of Sioux Falls directory linking to official pastorate websites.

    The diocesan page provides parish names and their official sites; schedules
    are read from those linked parish/pastorate pages, never from a third party.
    """

    DIRECTORY_URL = "https://sfcatholic.org/parishes/"
    BROWSER_HEADERS = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0 Safari/537.36"
        )
    }
    SITES = {
        "allsaintspastorate.org": "https://www.allsaintspastorate.org/",
        "holyfamilypastorate.org": "https://www.holyfamilypastorate.org/",
        "holyangelspastorate.com": "https://holyangelspastorate.com/worship",
    }
    _DAY_RE = re.compile(
        r"^(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)(?:day)?s?)\b",
        re.I,
    )

    def __init__(self, fetcher: Fetcher, url: str, *, limit: int | None = None) -> None:
        self.fetcher = fetcher
        self.url = url or self.DIRECTORY_URL
        self.limit = limit

    @staticmethod
    def _text_lines(soup: BeautifulSoup, selector: str) -> list[str]:
        lines: list[str] = []
        for node in soup.select(selector):
            text = " ".join(node.get_text(" ", strip=True).split())
            if text:
                lines.append(text)
        return lines

    @staticmethod
    def _matching_names(text: str, names: list[str]) -> list[str]:
        haystack = _alias(text)
        matches = [
            name for name in names if _alias(name) and _alias(name) in haystack
        ]
        if not matches:
            return []
        # Prefer the most specific name when one name contains another.
        return [max(matches, key=len)]

    @staticmethod
    def _city_from_note(note: str) -> str | None:
        if "," not in note:
            return None
        city = note.rsplit(",", 1)[1].strip(" .")
        if not city or len(city) > 40:
            return None
        if re.search(r"Spanish|English|academic|month|only", city, re.I):
            return None
        return city

    def _all_saints_events(self, soup: BeautifulSoup) -> list[tuple[str, str, str, str]]:
        events: list[tuple[str, str, str, str]] = []
        kind: str | None = None
        day: str | None = None
        current_parish: str | None = None
        for line in self._text_lines(soup, "h2, p"):
            upper = line.upper()
            if "MASS TIMES" in upper:
                kind, day, current_parish = "mass", None, None
                continue
            if "CONFESSION TIMES" in upper:
                kind, day, current_parish = "confession", None, None
                continue
            if upper == "ADORATION":
                kind, day, current_parish = "adoration", None, None
                continue
            if not kind:
                continue
            if re.fullmatch(
                r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)",
                line,
                re.I,
            ):
                days = parse_days(line)
                day = DAY_LABELS[days[0]] if days else None
                continue
            if not day:
                continue
            if kind == "adoration":
                if not re.search(r"\d{1,2}:\d{2}|\b\d{1,2}\s*[AP]M", line, re.I):
                    current_parish = line.rstrip(":")
                    continue
                match = re.match(
                    r"^(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)"
                    r"\s+(.+)$",
                    line,
                    re.I,
                )
                if match:
                    days = parse_days(match.group(1))
                    event_day = DAY_LABELS[days[0]] if days else day
                    raw = _normalize_time_token(match.group(2))
                else:
                    event_day, raw = day, _normalize_time_token(line)
                events.append((kind, event_day, raw, current_parish or ""))
                continue
            if " - " not in line:
                continue
            raw, parish = line.rsplit(" - ", 1)
            if not re.search(r"\d", raw):
                continue
            events.append((kind, day, _normalize_time_token(raw), parish.strip()))
        return events

    def _holy_family_events(self, soup: BeautifulSoup) -> list[tuple[str, str, str, str]]:
        events: list[tuple[str, str, str, str]] = []
        kind: str | None = None
        day: str | None = None
        for line in self._text_lines(soup, "h3, p"):
            lowered = line.lower()
            if lowered == "mass schedule":
                kind, day = "mass", None
                continue
            if lowered == "confessions":
                kind, day = "confession", None
                continue
            if lowered.startswith("we also have adoration in our parishes"):
                kind, day = "adoration", None
                continue
            if not kind:
                continue
            if self._DAY_RE.fullmatch(line):
                days = parse_days(line)
                day = DAY_LABELS[days[0]] if days else None
                continue
            if not day or not re.search(r"\d", line):
                continue
            match = re.match(
                r"^(\d{1,2}(?::\d{2})?(?:\s*-\s*\d{1,2}(?::\d{2})?)?"
                r"\s*(?:[AP]\.?M\.?)?)\s*,?\s*(.+)$",
                line,
                re.I,
            )
            if not match:
                continue
            raw = _normalize_time_token(match.group(1))
            if not re.search(r"[AP]\.?M\.?", raw, re.I):
                raw += " am"
            events.append((kind, day, raw, match.group(2).strip()))
        return events

    def _holy_angels_events(self, soup: BeautifulSoup, url: str) -> list[tuple[str, str, str, str]]:
        events: list[tuple[str, str, str, str]] = []
        kind: str | None = None
        for line in self._text_lines(soup, "h1, h2, li"):
            lowered = line.lower()
            if "masses" in lowered:
                kind, _ = "mass", None
                continue
            if "confessions" in lowered:
                kind = "confession"
                continue
            if not kind:
                continue
            for entry in _entries_from_text(kind, line, url):
                events.append(
                    (kind, entry["day_label"], entry["raw_text"], "")
                )
        return events

    def fetch_parishes(self) -> list[RawParish]:
        directory = BeautifulSoup(self.fetcher.get(self.url), "html.parser")
        links: dict[str, list[str]] = {host: [] for host in self.SITES}
        for anchor in directory.select("a[href]"):
            href = anchor.get("href") or ""
            if not href.startswith("http"):
                continue
            host = urlparse(href).netloc.lower().replace("www.", "")
            name = clean_text(anchor)
            if host in links and name and name not in links[host]:
                links[host].append(name)

        parishes: list[RawParish] = []
        by_host: dict[str, list[RawParish]] = {}
        for host, names in links.items():
            for name in names[: self.limit or 25]:
                latitude, longitude = _coords_for(None, "SD")
                parish = RawParish(
                    external_id=f"sf-{host}-{_alias(name)}",
                    name=name,
                    address=None,
                    city=None,
                    state="SD",
                    postal_code=None,
                    latitude=latitude,
                    longitude=longitude,
                    phone=None,
                    source_url=self.SITES[host],
                    website=self.SITES[host],
                    diocese="Diocese of Sioux Falls",
                )
                parishes.append(parish)
                by_host.setdefault(host, []).append(parish)

        for host, site_url in self.SITES.items():
            target_parishes = by_host.get(host, [])
            if not target_parishes:
                continue
            headers = self.BROWSER_HEADERS if host != "holyangelspastorate.com" else None
            try:
                soup = BeautifulSoup(
                    self.fetcher.get(site_url, headers=headers), "html.parser"
                )
            except FetchError:
                continue
            if "allsaints" in host:
                events = self._all_saints_events(soup)
            elif "holyfamily" in host:
                events = self._holy_family_events(soup)
            else:
                events = self._holy_angels_events(soup, site_url)

            for kind, day, raw, note in events:
                matched = self._matching_names(note, [item.name for item in target_parishes])
                recipients = (
                    [item for item in target_parishes if item.name in matched]
                    if matched
                    else target_parishes
                )
                city = self._city_from_note(note)
                for parish in recipients:
                    if city and not parish.city:
                        parish.city = city
                        parish.latitude, parish.longitude = _coords_for(city, "SD")
                    for entry in build_entries(
                        kind=kind,
                        day_label=day,
                        raw_text=raw,
                        note=note or None,
                        source_url=site_url,
                        confidence=0.9,
                    ):
                        if any(
                            existing["fingerprint"] == entry["fingerprint"]
                            for existing in parish.entries
                        ):
                            continue
                        parish.entries.append(entry)
        return [parish for parish in parishes if parish.entries][: self.limit or 25]


ADAPTERS = {
    "archmil_directory": ArchMilDirectoryAdapter,
    "archmil_place": ArchMilPlaceAdapter,
    "embedded_json_directory": EmbeddedScheduleDirectoryAdapter,
    "ecatholic_finder": EcatholicFinderAdapter,
    "css_schedule": CssScheduleAdapter,
    "state_seed_directory": StateSeedDirectoryAdapter,
    "dpi_gis_directory": DpiGisDirectoryAdapter,
    "wichita_directory": WichitaDirectoryAdapter,
    "bridgeport_api_directory": BridgeportApiDirectoryAdapter,
    "arkansas_mass_times": ArkansasMassTimesAdapter,
    "honolulu_liturgy_api": HonoluluLiturgyApiAdapter,
    "savannah_directory": SavannahDirectoryAdapter,
    "lexington_w2gm": LexingtonW2gmAdapter,
    "manchester_directory": ManchesterDirectoryAdapter,
    "charleston_parish_sitemap": CharlestonParishSitemapAdapter,
    "arlington_gmw": ArlingtonGmwAdapter,
    "seattle_aos_finder": SeattleAosFinderAdapter,
    "burlington_sitemap": BurlingtonSitemapAdapter,
    "sioux_falls_pastorates": SiouxFallsPastorateAdapter,
    "boise_parish_websites": BoiseParishWebsiteAdapter,
    "chicago_polonia_table": ChicagoPoloniaMassTimesAdapter,
    "archstl_mass_times": ArchStlMassTimesAdapter,
    "raleigh_services": RaleighServicesAdapter,
    "wvc_mass_times": WheelingCharlestonMassTimesAdapter,
}
