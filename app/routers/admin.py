import os

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import SessionLocal, get_db
from ..models import ScrapeJob, Source
from ..scraping.registry import load_source
from ..scraping.runner import (
    build_fetcher,
    enqueue_job,
    execute_job,
    get_status,
    run_pending_jobs,
    run_scrape,
)

router = APIRouter(prefix="/api/admin", tags=["admin"])


class ScrapeRequest(BaseModel):
    source: str = "archmil"
    limit: int | None = Field(default=None, ge=1, le=500)
    cities: list[str] | None = None
    force: bool = False
    queue: bool = False


class JobRunRequest(BaseModel):
    limit: int = Field(default=5, ge=1, le=25)


class SourceToggle(BaseModel):
    enabled: bool


def _authorize(x_admin_token: str | None) -> None:
    expected = os.getenv("PARISH_FINDER_ADMIN_TOKEN")
    if expected and x_admin_token != expected:
        raise HTTPException(status_code=401, detail="Invalid admin token")


def _source_dict(source: Source) -> dict:
    return {
        "key": source.key,
        "name": source.name,
        "url": source.url,
        "adapter": source.adapter,
        "place_adapter": source.place_adapter,
        "state": source.state,
        "enabled": source.enabled,
        "verified": source.verified,
        "notes": source.notes,
    }


@router.get("/status")
def status(x_admin_token: str | None = Header(default=None)):
    _authorize(x_admin_token)
    return get_status()


@router.get("/sources")
def sources(x_admin_token: str | None = Header(default=None)):
    _authorize(x_admin_token)
    return get_status()["sources"]


@router.put("/sources/{key}/enabled")
def set_source_enabled(
    key: str,
    payload: SourceToggle,
    db: Session = Depends(get_db),
    x_admin_token: str | None = Header(default=None),
):
    _authorize(x_admin_token)
    try:
        source = load_source(db, key)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    source.enabled = payload.enabled
    db.commit()
    return _source_dict(source)


@router.post("/scrape")
def scrape(
    payload: ScrapeRequest,
    x_admin_token: str | None = Header(default=None),
):
    _authorize(x_admin_token)
    with SessionLocal() as db:
        try:
            source = load_source(db, payload.source)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if payload.queue:
            job = enqueue_job(
                db,
                source_key=payload.source,
                max_parishes=payload.limit or source.default_limit,
                cities=set(payload.cities) if payload.cities else None,
                force=payload.force,
                requested_by="api",
            )
            db.commit()
            return {"queued": True, "job": job}

    with build_fetcher(force=payload.force) as fetcher:
        return run_scrape(
            fetcher,
            source_key=payload.source,
            limit=payload.limit,
            cities=set(payload.cities) if payload.cities else None,
            force=payload.force,
        )


@router.post("/jobs/run")
def run_jobs(
    payload: JobRunRequest,
    x_admin_token: str | None = Header(default=None),
):
    _authorize(x_admin_token)
    return {"jobs": run_pending_jobs(payload.limit)}


@router.get("/jobs")
def jobs(
    limit: int = 20,
    db: Session = Depends(get_db),
    x_admin_token: str | None = Header(default=None),
):
    _authorize(x_admin_token)
    from ..scraping.runner import _job_dict

    rows = db.scalars(
        select(ScrapeJob).order_by(ScrapeJob.created_at.desc()).limit(limit)
    ).all()
    return [_job_dict(job) for job in rows]


@router.get("/jobs/{job_id}")
def job(
    job_id: int,
    db: Session = Depends(get_db),
    x_admin_token: str | None = Header(default=None),
):
    _authorize(x_admin_token)
    from ..scraping.runner import _job_dict

    job_row = db.get(ScrapeJob, job_id)
    if job_row is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return _job_dict(job_row)
