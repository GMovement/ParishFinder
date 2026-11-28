"""Orchestrate multi-source scrapes, queue jobs, and report status."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import (
    CACHE_DIR,
    CACHE_TTL_SECONDS,
    DEFAULT_TIMEZONE,
    MAX_RETRIES,
    REQUEST_DELAY_SECONDS,
    REQUEST_TIMEOUT,
    RESPECT_ROBOTS,
    RETRY_BACKOFF_SECONDS,
    STATE_TIMEZONES,
    USER_AGENT,
)
from ..db import SessionLocal
from ..models import (
    DateOverride,
    Parish,
    ScheduleEntry,
    ScrapeJob,
    ScrapeRun,
    Source,
    utcnow,
)
from .http import Fetcher
from .registry import load_source, make_directory_adapter, make_place_adapter

_SOURCE_FIELDS = (
    "id", "key", "name", "url", "adapter", "place_adapter", "state",
    "timezone", "enabled", "default_limit", "city_filter_json", "request_delay",
)


def build_fetcher(
    *,
    force: bool = False,
    delay: float | None = None,
    respect_robots: bool | None = None,
) -> Fetcher:
    return Fetcher(
        user_agent=USER_AGENT,
        timeout=REQUEST_TIMEOUT,
        delay=delay or REQUEST_DELAY_SECONDS,
        cache_dir=Path(CACHE_DIR),
        cache_ttl=0 if force else CACHE_TTL_SECONDS,
        respect_robots=RESPECT_ROBOTS if respect_robots is None else respect_robots,
        max_retries=MAX_RETRIES,
        retry_backoff=RETRY_BACKOFF_SECONDS,
    )


def _source_info(key: str) -> dict:
    with SessionLocal() as session:
        source = load_source(session, key)
        return {field: getattr(source, field) for field in _SOURCE_FIELDS}


def _namespaced_id(source_key: str, external_id: str) -> str:
    return external_id if ":" in external_id else f"{source_key}:{external_id}"


def _timezone_for(source: dict, state: str | None) -> str:
    return source.get("timezone") or STATE_TIMEZONES.get(state or "", "") or DEFAULT_TIMEZONE


def _upsert_parish(session: Session, source: dict, raw, website: str | None) -> Parish:
    external_id = _namespaced_id(source["key"], raw.external_id)
    parish = session.scalar(
        select(Parish).where(Parish.external_id == external_id)
    )
    if parish is None:
        parish = Parish(external_id=external_id)
        session.add(parish)

    parish.name = raw.name
    parish.address = raw.address
    parish.city = raw.city
    parish.state = raw.state
    parish.postal_code = raw.postal_code
    parish.latitude = raw.latitude
    parish.longitude = raw.longitude
    parish.phone = raw.phone
    parish.website = website or raw.website
    parish.diocese = raw.diocese or source["name"]
    parish.timezone = _timezone_for(source, raw.state)
    parish.source_id = source["id"]
    parish.source_url = raw.source_url
    parish.last_seen_at = utcnow()
    return parish


def _upsert_entries(session: Session, parish: Parish, items: list[dict]) -> tuple[list[str], int]:
    by_fingerprint: dict[str, dict] = {}
    for item in items:
        if item.get("fingerprint"):
            by_fingerprint[item["fingerprint"]] = item

    for fingerprint, item in by_fingerprint.items():
        entry = session.scalar(
            select(ScheduleEntry).where(
                ScheduleEntry.parish_id == parish.id,
                ScheduleEntry.fingerprint == fingerprint,
            )
        )
        if entry is None:
            entry = ScheduleEntry(**item)
            entry.parish = parish
            session.add(entry)
        else:
            for key, value in item.items():
                if key not in {"id", "parish_id", "created_at"}:
                    setattr(entry, key, value)
        entry.last_verified_at = utcnow()
    return list(by_fingerprint), len(by_fingerprint)


def _upsert_overrides(session: Session, parish: Parish, items: list[dict]) -> tuple[list[tuple], int]:
    keys: list[tuple] = []
    by_key: dict[tuple, dict] = {}
    for item in items:
        try:
            override_date = date.fromisoformat(str(item["override_date"]))
        except (KeyError, ValueError):
            continue
        key = (override_date, item.get("kind", "mass"), int(item.get("start_minutes", 0)))
        keys.append(key)
        by_key[key] = {**item, "override_date": override_date}

    for key, item in by_key.items():
        override = session.scalar(
            select(DateOverride).where(
                DateOverride.parish_id == parish.id,
                DateOverride.override_date == key[0],
                DateOverride.kind == key[1],
                DateOverride.start_minutes == key[2],
            )
        )
        if override is None:
            override = DateOverride(**item)
            override.parish = parish
            session.add(override)
        else:
            for field, value in item.items():
                if field not in {"id", "parish_id", "created_at"}:
                    setattr(override, field, value)
    return keys, len(by_key)


def _cleanup_stale(
    session: Session,
    parish: Parish,
    fingerprints: list[str],
    override_keys: list[tuple],
) -> None:
    stale_entries = session.scalars(
        select(ScheduleEntry).where(
            ScheduleEntry.parish_id == parish.id,
            ScheduleEntry.fingerprint.not_in(fingerprints or [""]),
        )
    ).all()
    for entry in stale_entries:
        session.delete(entry)

    for override in session.scalars(
        select(DateOverride).where(DateOverride.parish_id == parish.id)
    ).all():
        key = (
            override.override_date,
            override.kind,
            override.start_minutes,
        )
        if key not in override_keys:
            session.delete(override)


def run_scrape(
    fetcher: Fetcher,
    *,
    source_key: str = "archmil",
    limit: int | None = None,
    cities: set[str] | None = None,
    force: bool = False,
) -> dict:
    """Scrape one source. ``cities=None`` uses the source's configured filter."""
    started = utcnow()
    errors: list[str] = []
    parishes_seen = 0
    entries_seen = 0
    entries_upserted = 0
    overrides_upserted = 0
    status = "ok"

    try:
        source = _source_info(source_key)
    except LookupError as exc:
        return {
            "status": "failed",
            "source_key": source_key,
            "parishes_seen": 0,
            "entries_seen": 0,
            "entries_upserted": 0,
            "overrides_upserted": 0,
            "errors": [str(exc)],
            "started_at": started,
            "finished_at": utcnow(),
        }

    if not source["enabled"]:
        return {
            "status": "skipped",
            "source_key": source_key,
            "parishes_seen": 0,
            "entries_seen": 0,
            "entries_upserted": 0,
            "overrides_upserted": 0,
            "errors": [f"Source {source_key!r} is disabled"],
            "started_at": started,
            "finished_at": utcnow(),
        }

    if source["request_delay"]:
        fetcher.set_host_delay(source["url"], source["request_delay"])

    try:
        directory = make_directory_adapter(fetcher, source, limit=limit)
        raw_parishes = directory.fetch_parishes()
    except Exception as exc:  # a failed directory should not crash the API
        raw_parishes = []
        errors.append(f"Directory fetch failed: {exc}")

    if cities is None and source["city_filter_json"]:
        try:
            cities = set(json.loads(source["city_filter_json"]))
        except json.JSONDecodeError:
            cities = None
    allowed = {city.lower() for city in cities} if cities is not None else None

    selected = []
    for raw in raw_parishes:
        if not raw.external_id:
            continue
        if allowed is not None and (raw.city or "").lower() not in allowed:
            continue
        selected.append(raw)
    selected = selected[: limit or source["default_limit"]]

    place_adapter = make_place_adapter(fetcher, source)

    with SessionLocal() as session:
        db_source = session.get(Source, source["id"])
        for raw in selected:
            try:
                if raw.has_schedule:
                    entries = raw.entries
                    overrides = raw.overrides
                    website = raw.website
                elif place_adapter is not None:
                    schedules = place_adapter.fetch_schedules(raw.source_url)
                    entries = schedules.entries
                    overrides = schedules.overrides
                    website = schedules.website or raw.website
                else:
                    entries = []
                    overrides = []
                    website = raw.website

                parish = _upsert_parish(session, source, raw, website)
                session.flush()
                fingerprints, upserted = _upsert_entries(session, parish, entries)
                override_keys, upserted_overrides = _upsert_overrides(
                    session, parish, overrides
                )
                _cleanup_stale(session, parish, fingerprints, override_keys)

                entries_seen += len(entries)
                entries_upserted += upserted
                overrides_upserted += upserted_overrides
                parishes_seen += 1
                session.commit()
            except Exception as exc:
                session.rollback()
                errors.append(f"{raw.name}: {exc}")

        db_source.last_scraped_at = utcnow()
        if not errors:
            db_source.last_success_at = utcnow()
            db_source.failure_count = 0
        else:
            db_source.failure_count = (db_source.failure_count or 0) + 1

        if errors and not parishes_seen:
            status = "failed"
        elif errors:
            status = "partial"

        run = ScrapeRun(
            source_key=source_key,
            source=source["url"],
            status=status,
            parishes_seen=parishes_seen,
            entries_seen=entries_seen,
            entries_upserted=entries_upserted,
            errors_json=json.dumps(errors) if errors else None,
            started_at=started,
            finished_at=utcnow(),
        )
        session.add(run)
        session.commit()
        result = {
            "status": status,
            "source_key": source_key,
            "source_name": source["name"],
            "parishes_seen": parishes_seen,
            "entries_seen": entries_seen,
            "entries_upserted": entries_upserted,
            "overrides_upserted": overrides_upserted,
            "errors": errors,
            "started_at": started,
            "finished_at": run.finished_at,
        }
    return result


def _run_summary(run: ScrapeRun | None) -> dict | None:
    if run is None:
        return None
    return {
        "id": run.id,
        "source_key": run.source_key,
        "status": run.status,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "parishes_seen": run.parishes_seen,
        "entries_upserted": run.entries_upserted,
    }


def get_status() -> dict:
    with SessionLocal() as session:
        parish_count = session.scalar(select(func.count()).select_from(Parish)) or 0
        entry_count = session.scalar(select(func.count()).select_from(ScheduleEntry)) or 0
        override_count = session.scalar(select(func.count()).select_from(DateOverride)) or 0

        runs = session.scalars(
            select(ScrapeRun).order_by(ScrapeRun.started_at.desc())
        ).all()
        last_by_source: dict[str, ScrapeRun] = {}
        for run in runs:
            if run.source_key and run.source_key not in last_by_source:
                last_by_source[run.source_key] = run

        sources = []
        for source in session.scalars(select(Source).order_by(Source.key)).all():
            count = session.scalar(
                select(func.count()).select_from(Parish).where(Parish.source_id == source.id)
            ) or 0
            sources.append(
                {
                    "key": source.key,
                    "name": source.name,
                    "state": source.state,
                    "enabled": source.enabled,
                    "verified": source.verified,
                    "parish_count": count,
                    "last_scraped_at": source.last_scraped_at,
                    "last_success_at": source.last_success_at,
                    "failure_count": source.failure_count,
                    "last_run": _run_summary(last_by_source.get(source.key)),
                }
            )

        return {
            "parish_count": parish_count,
            "entry_count": entry_count,
            "override_count": override_count,
            "sources": sources,
            "last_run": _run_summary(runs[0] if runs else None),
        }


def _job_dict(job: ScrapeJob) -> dict:
    return {
        "id": job.id,
        "source_key": job.source_key,
        "status": job.status,
        "max_parishes": job.max_parishes,
        "cities": json.loads(job.cities_json) if job.cities_json else None,
        "force": job.force,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
        "result": json.loads(job.result_json) if job.result_json else None,
        "error": job.error,
    }


def enqueue_job(
    session: Session,
    *,
    source_key: str,
    max_parishes: int,
    cities: set[str] | None,
    force: bool,
    requested_by: str | None = None,
) -> dict:
    job = ScrapeJob(
        source_key=source_key,
        status="queued",
        max_parishes=max_parishes,
        cities_json=json.dumps(sorted(cities)) if cities else None,
        force=force,
        requested_by=requested_by,
    )
    session.add(job)
    session.flush()
    return _job_dict(job)


def execute_job(job_id: int) -> dict:
    with SessionLocal() as session:
        job = session.get(ScrapeJob, job_id)
        if job is None:
            raise LookupError(f"Job {job_id} not found")
        if job.status in {"running", "done"}:
            return _job_dict(job)
        source_key = job.source_key
        max_parishes = job.max_parishes
        cities = set(json.loads(job.cities_json)) if job.cities_json else None
        force = job.force
        job.status = "running"
        job.started_at = utcnow()
        session.commit()

    result: dict
    try:
        with build_fetcher(force=force) as fetcher:
            result = run_scrape(
                fetcher,
                source_key=source_key,
                limit=max_parishes,
                cities=cities,
                force=force,
            )
    except Exception as exc:
        result = {
            "status": "failed",
            "source_key": source_key,
            "errors": [str(exc)],
            "started_at": utcnow(),
            "finished_at": utcnow(),
        }

    with SessionLocal() as session:
        job = session.get(ScrapeJob, job_id)
        assert job is not None
        job.status = "done" if result.get("status") in {"ok", "partial", "skipped"} else "failed"
        job.finished_at = utcnow()
        job.result_json = json.dumps(result, default=str)
        job.error = "; ".join(result.get("errors", [])) or None
        session.commit()
        return _job_dict(job)


def run_pending_jobs(limit: int = 5) -> list[dict]:
    with SessionLocal() as session:
        job_ids = list(
            session.scalars(
                select(ScrapeJob.id)
                .where(ScrapeJob.status == "queued")
                .order_by(ScrapeJob.created_at)
                .limit(limit)
            ).all()
        )
    return [execute_job(job_id) for job_id in job_ids]
