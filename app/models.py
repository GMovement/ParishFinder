from datetime import date, datetime, timezone

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    """Naive UTC timestamp (consistent across SQLite and Python comparisons)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Source(Base):
    """One diocesan directory (or other upstream dataset) we scrape."""

    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(160))
    url: Mapped[str] = mapped_column(String(500))
    adapter: Mapped[str] = mapped_column(String(64))
    place_adapter: Mapped[str | None] = mapped_column(String(64), nullable=True)
    state: Mapped[str | None] = mapped_column(String(10), nullable=True)
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    verified: Mapped[bool] = mapped_column(
        Boolean, default=False, comment="Adapter checked against live markup"
    )
    default_limit: Mapped[int] = mapped_column(Integer, default=100)
    city_filter_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_delay: Mapped[float | None] = mapped_column(Float, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_scraped_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    failure_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )

    parishes: Mapped[list["Parish"]] = relationship(back_populates="source")

    def __repr__(self) -> str:
        return f"<Source {self.key!r} enabled={self.enabled}>"


class Parish(Base):
    __tablename__ = "parishes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Namespaced as "<source key>:<upstream id>" so IDs from different
    # dioceses cannot collide.
    external_id: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    address: Mapped[str | None] = mapped_column(String(300), nullable=True)
    city: Mapped[str | None] = mapped_column(String(100), nullable=True)
    state: Mapped[str | None] = mapped_column(String(50), nullable=True)
    postal_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    website: Mapped[str | None] = mapped_column(String(300), nullable=True)
    diocese: Mapped[str] = mapped_column(String(120), nullable=False)
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("sources.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )

    source: Mapped[Source | None] = relationship(back_populates="parishes")
    entries: Mapped[list["ScheduleEntry"]] = relationship(
        back_populates="parish", cascade="all, delete-orphan"
    )
    overrides: Mapped[list["DateOverride"]] = relationship(
        back_populates="parish", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<Parish {self.id} {self.name!r}>"


class ScheduleEntry(Base):
    __tablename__ = "schedule_entries"
    __table_args__ = (
        UniqueConstraint("parish_id", "fingerprint", name="uq_parish_fingerprint"),
        Index("ix_entries_lookup", "kind", "day_index", "start_minutes"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    parish_id: Mapped[int] = mapped_column(
        ForeignKey("parishes.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # mass|confession|adoration
    day_index: Mapped[int] = mapped_column(Integer, nullable=False)  # Mon=0 .. Sun=6
    day_label: Mapped[str] = mapped_column(String(20), nullable=False)
    start_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    end_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    language: Mapped[str | None] = mapped_column(String(120), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    source_kind: Mapped[str] = mapped_column(
        String(64), nullable=False, default="diocese"
    )
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )

    parish: Mapped[Parish] = relationship(back_populates="entries")

    def __repr__(self) -> str:
        return (
            f"<ScheduleEntry {self.kind} day={self.day_index} "
            f"start={self.start_minutes}>"
        )


class DateOverride(Base):
    """A one-off schedule change (holy day, summer schedule, etc.)."""

    __tablename__ = "date_overrides"
    __table_args__ = (
        UniqueConstraint(
            "parish_id", "override_date", "kind", "start_minutes",
            name="uq_parish_date_override",
        ),
        Index("ix_overrides_date", "override_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    parish_id: Mapped[int] = mapped_column(
        ForeignKey("parishes.id", ondelete="CASCADE"), nullable=False
    )
    override_date: Mapped[date] = mapped_column(Date, nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    start_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    end_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    parish: Mapped[Parish] = relationship(back_populates="overrides")


class ScrapeRun(Base):
    __tablename__ = "scrape_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    source: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    parishes_seen: Mapped[int] = mapped_column(Integer, default=0)
    entries_seen: Mapped[int] = mapped_column(Integer, default=0)
    entries_upserted: Mapped[int] = mapped_column(Integer, default=0)
    errors_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ScrapeJob(Base):
    """A queued unit of work, so a scheduler can enqueue without scraping inline."""

    __tablename__ = "scrape_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued")
    requested_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    max_parishes: Mapped[int] = mapped_column(Integer, default=100)
    cities_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    force: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
