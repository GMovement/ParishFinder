"""Turn messy schedule text into structured weekday/time entries."""

import hashlib
import re

DAY_FULL = (
    "MONDAY",
    "TUESDAY",
    "WEDNESDAY",
    "THURSDAY",
    "FRIDAY",
    "SATURDAY",
    "SUNDAY",
)
DAY_ABBR = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
DAY_LABELS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_DAY_LOOKUP = {name: i for i, name in enumerate(DAY_FULL)}
_DAY_LOOKUP.update({name: i for i, name in enumerate(DAY_ABBR)})
_DAY_LOOKUP.update({"TUES": 1, "WEDS": 2, "THURS": 3})

_TIME_RE = re.compile(
    r"(\d{1,2})(?::(\d{2}))?\s*\.?\s*(a\.?m\.?|p\.?m\.?)", re.IGNORECASE
)
_RANGE_RE = re.compile(
    r"(\d{1,2}(?::\d{2})?\s*\.?\s*a\.?m\.?|\d{1,2}(?::\d{2})?\s*\.?\s*p\.?m\.?)"
    r"\s*(?:to|until|through|thru|-|–|—)\s*"
    r"(\d{1,2}(?::\d{2})?\s*\.?\s*a\.?m\.?|\d{1,2}(?::\d{2})?\s*\.?\s*p\.?m\.?)",
    re.IGNORECASE,
)

_LANGUAGES = {
    "english": "English",
    "español": "Español",
    "espanol": "Español",
    "spanish": "Spanish",
    "polish": "Polish",
    "german": "German",
    "italian": "Italian",
    "vietnamese": "Vietnamese",
    "tagalog": "Tagalog",
    "french": "French",
    "korean": "Korean",
    "croatian": "Croatian",
    "latvian": "Latvian",
}


def parse_time(text: str | None) -> int | None:
    """Return minutes since midnight for the first time found in *text*."""
    if not text:
        return None
    value = text.lower()
    if "midnight" in value:
        return 0
    if "noon" in value:
        return 720
    match = _TIME_RE.search(value)
    if not match:
        return None
    hour = int(match.group(1))
    minute = int(match.group(2) or 0)
    if hour > 23 or minute > 59:
        return None
    meridiem = match.group(3).replace(".", "")
    if meridiem == "am":
        hour = 0 if hour == 12 else hour
    else:
        hour = hour if hour == 12 else hour + 12
    return hour * 60 + minute


def parse_time_range(text: str | None) -> tuple[int, int] | None:
    if not text:
        return None
    match = _RANGE_RE.search(text)
    if not match:
        return None
    start = parse_time(match.group(1))
    end = parse_time(match.group(2))
    if start is None or end is None:
        return None
    return start, end


def parse_days(label: str | None) -> list[int]:
    """Map 'MONDAY', 'Mon-Fri', 'Daily', etc. to 0=Mon .. 6=Sun."""
    if not label:
        return []
    value = label.upper().replace(".", "").replace(":", " ").strip()
    if "DAILY" in value or "EVERY DAY" in value:
        return list(range(7))
    if "WEEKDAY" in value:
        return list(range(5))
    if "WEEKEND" in value:
        return [5, 6]

    range_match = re.match(r"^([A-Z]+)\s*(?:-|–|TO)\s*([A-Z]+)$", value)
    if range_match and range_match.group(1) in _DAY_LOOKUP and range_match.group(2) in _DAY_LOOKUP:
        first = _DAY_LOOKUP[range_match.group(1)]
        last = _DAY_LOOKUP[range_match.group(2)]
        return list(range(first, last + 1))

    found: set[int] = set()
    for token in re.split(r"[,/&+]|\s+(?:AND\s+)?", value):
        token = token.strip()
        if token.endswith("S") and token[:-1] in _DAY_LOOKUP:
            token = token[:-1]
        if token in _DAY_LOOKUP:
            found.add(_DAY_LOOKUP[token])
    return sorted(found)


def classify_kind(label: str | None) -> str | None:
    if not label:
        return None
    value = label.lower()
    if "confession" in value or "reconciliation" in value or "penance" in value:
        return "confession"
    if "adoration" in value or "holy hour" in value or "eucharistic" in value:
        return "adoration"
    if "mass" in value:
        return "mass"
    return None


def parse_languages(text: str | None) -> str | None:
    if not text:
        return None
    lowered = text.lower()
    found: list[str] = []
    for key, canonical in _LANGUAGES.items():
        if re.search(rf"\b{re.escape(key)}\b", lowered) and canonical not in found:
            found.append(canonical)
    return ", ".join(found) or None


def make_entry(
    *,
    kind: str,
    day: int,
    start: int,
    end: int | None = None,
    language: str | None = None,
    note: str | None = None,
    raw_text: str | None = None,
    source_url: str | None = None,
    source_kind: str = "diocese",
    confidence: float = 1.0,
) -> dict:
    """Build a single structured entry with a stable deduplication fingerprint."""
    fingerprint_source = "|".join(
        [
            kind,
            str(day),
            str(start),
            str(end or ""),
            language or "",
        ]
    )
    fingerprint = hashlib.sha1(fingerprint_source.encode("utf-8")).hexdigest()
    return {
        "kind": kind,
        "day_index": day,
        "day_label": DAY_LABELS[day],
        "start_minutes": start,
        "end_minutes": end,
        "language": language,
        "note": note,
        "raw_text": raw_text,
        "source_url": source_url,
        "source_kind": source_kind,
        "confidence": confidence,
        "fingerprint": f"{fingerprint}-{day}",
    }


def build_entries(
    *,
    kind: str,
    day_label: str,
    raw_text: str,
    note: str | None,
    source_url: str | None,
    language: str | None = None,
    source_kind: str = "diocese",
    confidence: float = 1.0,
) -> list[dict]:
    """Build one dict per weekday covered by a schedule line."""
    days = parse_days(day_label)
    start = parse_time(raw_text)
    if not days or start is None:
        return []

    end: int | None = None
    time_range = parse_time_range(note) or parse_time_range(raw_text)
    if time_range and abs(time_range[0] - start) <= 15:
        end = time_range[1]
        if end <= start:  # e.g. 10 PM - 1 AM
            end += 24 * 60

    return [
        make_entry(
            kind=kind,
            day=day,
            start=start,
            end=end,
            language=language or parse_languages(f"{raw_text} {note or ''}"),
            note=note,
            raw_text=raw_text,
            source_url=source_url,
            source_kind=source_kind,
            confidence=confidence,
        )
        for day in days
    ]
