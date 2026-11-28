from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, computed_field

from .geo import format_clock


class ScheduleEntryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    day_index: int
    day_label: str
    start_minutes: int
    end_minutes: int | None = None
    language: str | None = None
    note: str | None = None
    raw_text: str | None = None
    source_url: str | None = None
    source_kind: str | None = None
    confidence: float = 1.0
    last_verified_at: datetime | None = None
    day_offset: int | None = None

    @computed_field
    @property
    def start_time(self) -> str:
        return format_clock(self.start_minutes) or ""

    @computed_field
    @property
    def end_time(self) -> str | None:
        return format_clock(self.end_minutes)


class DateOverrideOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    override_date: date
    kind: str
    start_minutes: int
    end_minutes: int | None = None
    note: str | None = None
    source_url: str | None = None

    @computed_field
    @property
    def start_time(self) -> str:
        return format_clock(self.start_minutes) or ""

    @computed_field
    @property
    def end_time(self) -> str | None:
        return format_clock(self.end_minutes)


class ParishSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    external_id: str
    name: str
    address: str | None = None
    city: str | None = None
    state: str | None = None
    postal_code: str | None = None
    latitude: float
    longitude: float
    phone: str | None = None
    website: str | None = None
    diocese: str
    source_key: str | None = None
    source_name: str | None = None
    timezone: str | None = None
    source_url: str | None = None
    last_checked_at: datetime | None = None
    distance_miles: float
    kinds: list[str] = []
    next_entries: list[ScheduleEntryOut] = []


class ParishDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    external_id: str
    name: str
    address: str | None = None
    city: str | None = None
    state: str | None = None
    postal_code: str | None = None
    latitude: float
    longitude: float
    phone: str | None = None
    website: str | None = None
    diocese: str
    source_key: str | None = None
    source_name: str | None = None
    timezone: str | None = None
    source_url: str | None = None
    last_checked_at: datetime | None = None
    entries: list[ScheduleEntryOut] = []
    overrides: list[DateOverrideOut] = []


class SearchResponse(BaseModel):
    center_lat: float
    center_lon: float
    center_label: str
    radius_miles: float
    kinds: list[str]
    day_index: int | None = None
    after_minutes: int | None = None
    before_minutes: int | None = None
    total: int
    results: list[ParishSummary]
    generated_at: datetime


class PlaceSuggestion(BaseModel):
    label: str
    subtitle: str
    lat: float
    lon: float
    type: str


class SourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    key: str
    name: str
    state: str | None = None
    enabled: bool
    verified: bool
    parish_count: int = 0
    last_success_at: datetime | None = None


class ScrapeResult(BaseModel):
    status: str
    parishes_seen: int = 0
    entries_seen: int = 0
    entries_upserted: int = 0
    errors: list[str] = []
    started_at: datetime
    finished_at: datetime | None = None
