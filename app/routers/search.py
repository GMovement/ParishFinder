from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import (
    DEFAULT_CENTER_LABEL,
    DEFAULT_CENTER_LAT,
    DEFAULT_CENTER_LON,
    DEFAULT_RADIUS_MILES,
    DEFAULT_TIMEZONE,
    LOCAL_TIMEZONE,
    STATE_TIMEZONES,
)
from ..db import get_db
from ..geo import bounding_box, haversine_miles, parse_clock
from ..models import Parish, ScheduleEntry
from ..schemas import ParishSummary, ScheduleEntryOut, SearchResponse

router = APIRouter(prefix="/api", tags=["search"])

VALID_KINDS = {"mass", "confession", "adoration"}


def _parse_kinds(raw: str | None) -> list[str]:
    if not raw:
        return sorted(VALID_KINDS)
    kinds = {part.strip().lower() for part in raw.split(",") if part.strip()}
    unknown = kinds - VALID_KINDS
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown kind(s): {sorted(unknown)}")
    return sorted(kinds)


def _parse_clock_param(value: str | None, name: str) -> int | None:
    try:
        return parse_clock(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _today_for(parish: Parish) -> int:
    tz_name = (
        parish.timezone
        or STATE_TIMEZONES.get(parish.state or "")
        or DEFAULT_TIMEZONE
        or LOCAL_TIMEZONE
    )
    try:
        return datetime.now(ZoneInfo(tz_name)).weekday()
    except Exception:
        return datetime.now(ZoneInfo(LOCAL_TIMEZONE)).weekday()


@router.get("/search", response_model=SearchResponse)
def search(
    lat: float = Query(DEFAULT_CENTER_LAT),
    lon: float = Query(DEFAULT_CENTER_LON),
    radius: float = Query(DEFAULT_RADIUS_MILES, ge=0.1, le=100),
    kinds: str | None = Query(None, description="Comma-separated: mass,confession,adoration"),
    day: int | None = Query(None, ge=0, le=6, description="0=Mon .. 6=Sun"),
    after: str | None = Query(None, description="HH:MM in 24-hour local time"),
    before: str | None = Query(None, description="HH:MM in 24-hour local time"),
    q: str | None = Query(None, description="Filter by parish name/city/address"),
    label: str = Query(DEFAULT_CENTER_LABEL),
    db: Session = Depends(get_db),
):
    kind_list = _parse_kinds(kinds)
    after_minutes = _parse_clock_param(after, "after")
    before_minutes = _parse_clock_param(before, "before")
    if (
        after_minutes is not None
        and before_minutes is not None
        and before_minutes < after_minutes
    ):
        raise HTTPException(status_code=400, detail="'before' must be after 'after'")

    lat_min, lat_max, lon_min, lon_max = bounding_box(lat, lon, radius)
    candidates = db.scalars(
        select(Parish).where(
            Parish.latitude.between(lat_min, lat_max),
            Parish.longitude.between(lon_min, lon_max),
        )
    ).all()

    nearby: list[tuple[Parish, float]] = []
    for parish in candidates:
        distance = haversine_miles(lat, lon, parish.latitude, parish.longitude)
        if distance <= radius:
            if q and q.strip().lower() not in " ".join(
                filter(
                    None,
                    [parish.name, parish.address, parish.city, parish.postal_code],
                )
            ).lower():
                continue
            nearby.append((parish, distance))
    nearby.sort(key=lambda item: item[1])

    parish_ids = [parish.id for parish, _ in nearby]
    entries_by_parish: dict[int, list[ScheduleEntry]] = {}
    if parish_ids:
        for entry in db.scalars(
            select(ScheduleEntry).where(ScheduleEntry.parish_id.in_(parish_ids))
        ).all():
            entries_by_parish.setdefault(entry.parish_id, []).append(entry)

    results: list[ParishSummary] = []
    for parish, distance in nearby:
        today = _today_for(parish)
        matching = [
            entry
            for entry in entries_by_parish.get(parish.id, [])
            if entry.kind in kind_list
            and (day is None or entry.day_index == day)
            and (after_minutes is None or entry.start_minutes >= after_minutes)
            and (before_minutes is None or entry.start_minutes <= before_minutes)
        ]
        if not matching:
            # The sacraments/day/time filters belong to the result set, not
            # just the times shown on a card: drop parishes with no matches.
            continue
        matching.sort(
            key=lambda entry: (
                (entry.day_index - today) % 7,
                entry.start_minutes,
            )
        )
        next_entries = []
        for entry in matching[:5]:
            item = ScheduleEntryOut.model_validate(entry)
            item.day_offset = (entry.day_index - today) % 7
            next_entries.append(item)

        verified = [entry.last_verified_at for entry in matching if entry.last_verified_at]
        results.append(
            ParishSummary(
                id=parish.id,
                external_id=parish.external_id,
                name=parish.name,
                address=parish.address,
                city=parish.city,
                state=parish.state,
                postal_code=parish.postal_code,
                latitude=parish.latitude,
                longitude=parish.longitude,
                phone=parish.phone,
                website=parish.website,
                diocese=parish.diocese,
                source_key=parish.source.key if parish.source else None,
                source_name=parish.source.name if parish.source else parish.diocese,
                timezone=parish.timezone,
                source_url=parish.source_url,
                last_checked_at=max(verified) if verified else parish.last_seen_at,
                distance_miles=round(distance, 2),
                kinds=sorted({entry.kind for entry in matching}),
                next_entries=next_entries,
            )
        )

    return SearchResponse(
        center_lat=lat,
        center_lon=lon,
        center_label=label,
        radius_miles=radius,
        kinds=kind_list,
        day_index=day,
        after_minutes=after_minutes,
        before_minutes=before_minutes,
        total=len(results),
        results=results,
        generated_at=datetime.now(timezone.utc).replace(tzinfo=None),
    )
