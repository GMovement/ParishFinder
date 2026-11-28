"""Registry of upstream sources.

A source is mostly configuration: which diocese it belongs to, which adapter
reads it, and polite-crawl settings. Only a genuinely new HTML layout needs a
new Python adapter.
"""

from __future__ import annotations

import inspect
import json
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import (
    DEFAULT_TIMEZONE,
    METRO_CITIES,
    REQUEST_DELAY_SECONDS,
    STATE_TIMEZONES,
)
from ..models import Source
from .adapters import ADAPTERS


@dataclass(frozen=True)
class SourceConfig:
    key: str
    name: str
    url: str
    adapter: str
    state: str
    timezone: str = DEFAULT_TIMEZONE
    place_adapter: str | None = None
    enabled: bool = True
    verified: bool = False
    default_limit: int = 60
    cities: frozenset[str] | None = None
    request_delay: float = REQUEST_DELAY_SECONDS
    notes: str | None = None


SOURCE_CONFIGS: dict[str, SourceConfig] = {
    "archmil": SourceConfig(
        key="archmil",
        name="Archdiocese of Milwaukee",
        url="https://www.archmil.org/parishes/Find-Parish.htm",
        adapter="archmil_directory",
        place_adapter="archmil_place",
        state="WI",
        timezone="America/Chicago",
        verified=True,
        default_limit=100,
        cities=frozenset(METRO_CITIES),
        notes=(
            "Verified: directory entries expose data-place-id/lat/lng/url; place "
            "pages expose service columns. Legacy v1 IDs were namespaced."
        ),
    ),
    "archny": SourceConfig(
        key="archny",
        name="Archdiocese of New York",
        url="https://archny.org/parish-finder",
        adapter="embedded_json_directory",
        state="NY",
        timezone="America/New_York",
        verified=True,
        default_limit=60,
        notes=(
            "Verified: .pf-item nodes carry lat/lng/address/url and a JSON "
            "data-schedule attribute, so no per-parish fetch is needed."
        ),
    ),
    "tucson": SourceConfig(
        key="tucson",
        name="Diocese of Tucson",
        url="https://diocesetucson.org/parishfinder",
        adapter="ecatholic_finder",
        state="AZ",
        timezone="America/Phoenix",
        verified=True,
        default_limit=60,
        notes=(
            "Verified: shared eCatholic parish finder. li.site nodes include "
            "coordinates and Mass/Confession/Adoration blocks on the same page. "
            "0,0 placeholder coordinates are skipped."
        ),
    ),
    "state_seed": SourceConfig(
        key="state_seed",
        name="State Coverage Seeds (official cathedrals)",
        url="https://www.usccb.org/bring-good-news-home/parish-directory",
        adapter="state_seed_directory",
        state=None,
        timezone=None,
        verified=True,
        default_limit=100,
        notes=(
            "Curated official cathedral/parish pages establishing at least one "
            "parish per state. Locations are sourced; schedule times are not "
            "fabricated and vary by parish."
        ),
    ),
}


_CATALOG_FILE = Path(__file__).with_name("source_catalog.json")


def _load_catalog() -> dict[str, SourceConfig]:
    """Load additional dioceses from a data-only catalog file.

    This keeps adding a newly verified official directory to a JSON edit rather
    than a code change. Built-in pilot sources always win on key collisions.
    """
    if not _CATALOG_FILE.exists():
        return {}
    records = json.loads(_CATALOG_FILE.read_text(encoding="utf-8"))
    loaded: dict[str, SourceConfig] = {}
    for record in records:
        data = dict(record)
        cities = data.pop("cities", None)
        if isinstance(cities, list):
            data["cities"] = frozenset(cities)
        if not data.get("timezone") and data.get("state"):
            data["timezone"] = STATE_TIMEZONES.get(data["state"], DEFAULT_TIMEZONE)
        config = SourceConfig(**data)
        if config.adapter not in ADAPTERS:
            raise ValueError(
                f"Catalog source {config.key!r} uses unknown adapter "
                f"{config.adapter!r}"
            )
        loaded[config.key] = config
    return loaded


SOURCE_CONFIGS.update(_load_catalog())


def get_config(key: str) -> SourceConfig:
    try:
        return SOURCE_CONFIGS[key]
    except KeyError as exc:
        raise LookupError(
            f"Unknown source {key!r}. Known sources: {', '.join(SOURCE_CONFIGS)}"
        ) from exc


def sync_sources(session: Session) -> list[Source]:
    """Insert new sources and refresh code-owned metadata.

    ``enabled`` is deliberately not overwritten so an operator can pause a
    noisy source without editing code.
    """
    existing = {
        source.key: source for source in session.scalars(select(Source)).all()
    }
    changed: list[Source] = []
    for config in SOURCE_CONFIGS.values():
        source = existing.get(config.key)
        if source is None:
            source = Source(
                key=config.key,
                name=config.name,
                url=config.url,
                adapter=config.adapter,
                place_adapter=config.place_adapter,
                state=config.state,
                timezone=config.timezone,
                enabled=config.enabled,
                verified=config.verified,
                default_limit=config.default_limit,
                city_filter_json=(
                    json.dumps(sorted(config.cities)) if config.cities else None
                ),
                request_delay=config.request_delay,
                notes=config.notes,
            )
            session.add(source)
            changed.append(source)
            continue

        # Code-owned fields can be updated; operator-owned ``enabled`` stays.
        source.name = config.name
        source.url = config.url
        source.adapter = config.adapter
        source.place_adapter = config.place_adapter
        source.state = config.state
        source.timezone = config.timezone
        source.verified = config.verified
        source.default_limit = config.default_limit
        source.city_filter_json = (
            json.dumps(sorted(config.cities)) if config.cities else None
        )
        source.request_delay = config.request_delay
        source.notes = config.notes
        changed.append(source)
    return changed


def load_source(session: Session, key: str) -> Source:
    source = session.scalar(select(Source).where(Source.key == key))
    if source is None:
        sync_sources(session)
        session.flush()
        source = session.scalar(select(Source).where(Source.key == key))
    if source is None:
        raise LookupError(f"Unknown source {key!r}")
    return source


def _source_value(source, field: str):
    if isinstance(source, dict):
        return source.get(field)
    return getattr(source, field)


def make_directory_adapter(fetcher, source, *, limit: int | None = None):
    adapter_name = _source_value(source, "adapter")
    adapter_class = ADAPTERS.get(adapter_name)
    if adapter_class is None:
        raise ValueError(
            f"Unknown directory adapter {adapter_name!r}; "
            f"available: {', '.join(sorted(ADAPTERS))}"
        )
    kwargs: dict = {}
    parameters = inspect.signature(adapter_class).parameters
    if "limit" in parameters:
        kwargs["limit"] = limit or _source_value(source, "default_limit")
    if "state" in parameters:
        kwargs["state"] = _source_value(source, "state")
    return adapter_class(fetcher, _source_value(source, "url"), **kwargs)


def make_place_adapter(fetcher, source):
    adapter_name = _source_value(source, "place_adapter")
    if not adapter_name:
        return None
    adapter_class = ADAPTERS.get(adapter_name)
    if adapter_class is None:
        raise ValueError(
            f"Unknown place adapter {adapter_name!r}; "
            f"available: {', '.join(sorted(ADAPTERS))}"
        )
    return adapter_class(fetcher)
