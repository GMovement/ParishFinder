from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import TARGET_PARISHES_PER_STATE, US_STATES
from ..db import get_db
from ..models import DateOverride, Parish, ScheduleEntry, Source
from ..schemas import DateOverrideOut, ParishDetail, ScheduleEntryOut, SourceOut

router = APIRouter(prefix="/api", tags=["parishes"])

_ORDER = {"mass": 0, "confession": 1, "adoration": 2}


@router.get("/parishes/{parish_id}", response_model=ParishDetail)
def get_parish(parish_id: int, db: Session = Depends(get_db)):
    parish = db.get(Parish, parish_id)
    if parish is None:
        raise HTTPException(status_code=404, detail="Parish not found")

    entries = db.scalars(
        select(ScheduleEntry).where(ScheduleEntry.parish_id == parish_id)
    ).all()
    ordered = sorted(
        entries,
        key=lambda entry: (
            _ORDER.get(entry.kind, 9),
            entry.day_index,
            entry.start_minutes,
        ),
    )
    overrides = db.scalars(
        select(DateOverride)
        .where(DateOverride.parish_id == parish_id)
        .order_by(DateOverride.override_date, DateOverride.start_minutes)
    ).all()
    return ParishDetail(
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
        last_checked_at=max(
            (entry.last_verified_at for entry in entries if entry.last_verified_at),
            default=parish.last_seen_at,
        ),
        entries=[ScheduleEntryOut.model_validate(entry) for entry in ordered],
        overrides=[DateOverrideOut.model_validate(item) for item in overrides],
    )


@router.get("/sources", response_model=list[SourceOut])
def list_sources(db: Session = Depends(get_db)):
    rows = db.execute(
        select(
            Source,
            func.count(Parish.id).label("parish_count"),
        )
        .outerjoin(Parish, Parish.source_id == Source.id)
        .where(Source.enabled.is_(True))
        .group_by(Source.id)
        .order_by(Source.key)
    ).all()
    return [
        SourceOut(
            key=source.key,
            name=source.name,
            state=source.state,
            enabled=source.enabled,
            verified=source.verified,
            parish_count=parish_count,
            last_success_at=source.last_success_at,
        )
        for source, parish_count in rows
    ]


@router.get("/coverage")
def coverage(db: Session = Depends(get_db)):
    """State coverage of parishes that actually have indexed schedule times."""
    all_rows = db.execute(
        select(Parish.state, func.count(Parish.id))
        .where(Parish.state.is_not(None))
        .group_by(Parish.state)
    ).all()
    timed_rows = db.execute(
        select(Parish.state, func.count(func.distinct(Parish.id)))
        .join(ScheduleEntry, ScheduleEntry.parish_id == Parish.id)
        .where(Parish.state.is_not(None))
        .group_by(Parish.state)
    ).all()
    all_counts = {state: count for state, count in all_rows if state in US_STATES}
    timed_counts = {state: count for state, count in timed_rows if state in US_STATES}
    covered = sorted(state for state, count in timed_counts.items() if count > 0)
    meeting = sorted(
        state for state, count in timed_counts.items()
        if count >= TARGET_PARISHES_PER_STATE
    )
    under = [
        {
            "state": state,
            "timed_parishes": timed_counts.get(state, 0),
            "needed": TARGET_PARISHES_PER_STATE - timed_counts.get(state, 0),
        }
        for state in US_STATES
        if timed_counts.get(state, 0) < TARGET_PARISHES_PER_STATE
    ]
    return {
        "target_per_state": TARGET_PARISHES_PER_STATE,
        "target_states": len(US_STATES),
        "states_covered": len(covered),
        "states_meeting_target": len(meeting),
        "missing_states": sorted(set(US_STATES) - set(covered)),
        "under_target": under,
        "parish_counts": {
            state: all_counts[state] for state in sorted(all_counts)
        },
        "timed_parish_counts": {
            state: timed_counts[state] for state in sorted(timed_counts)
        },
    }
