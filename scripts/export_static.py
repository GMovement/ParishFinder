"""Build a static GitHub Pages site from the local parish database.

The FastAPI backend cannot run on GitHub Pages, so this exports the current
database as JSON and writes a self-contained ``docs/`` site that does its
search/filtering in the browser.

Usage:
    python -m scripts.export_static
    python -m scripts.export_static --out docs
"""

from __future__ import annotations

import argparse
import json
import shutil
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import func, select

from app.config import (
    DEFAULT_TIMEZONE,
    LOCAL_TIMEZONE,
    STATE_TIMEZONES,
    STATIC_DIR,
    TARGET_PARISHES_PER_STATE,
    US_STATES,
)
from app.db import SessionLocal
from app.gazetteer import PLACES
from app.geo import format_clock
from app.models import DateOverride, Parish, ScheduleEntry, Source


def _iso(value: datetime | date | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat() + "Z"
    return value.isoformat()


def _entry_payload(entry: ScheduleEntry) -> dict:
    return {
        "id": entry.id,
        "kind": entry.kind,
        "day_index": entry.day_index,
        "day_label": entry.day_label,
        "start_minutes": entry.start_minutes,
        "end_minutes": entry.end_minutes,
        "language": entry.language,
        "note": entry.note,
        "source_url": entry.source_url,
        "source_kind": entry.source_kind,
        "confidence": entry.confidence,
        "last_verified_at": _iso(entry.last_verified_at),
        "start_time": format_clock(entry.start_minutes) or "",
        "end_time": format_clock(entry.end_minutes),
    }


def _override_payload(item: DateOverride) -> dict:
    return {
        "id": item.id,
        "override_date": _iso(item.override_date),
        "kind": item.kind,
        "start_minutes": item.start_minutes,
        "end_minutes": item.end_minutes,
        "note": item.note,
        "source_url": item.source_url,
        "start_time": format_clock(item.start_minutes) or "",
        "end_time": format_clock(item.end_minutes),
    }


def _parish_payload(parish: Parish) -> dict:
    verified = [
        entry.last_verified_at for entry in parish.entries
        if entry.last_verified_at is not None
    ]
    timezone_name = (
        parish.timezone
        or STATE_TIMEZONES.get(parish.state or "")
        or DEFAULT_TIMEZONE
        or LOCAL_TIMEZONE
    )
    return {
        "id": parish.id,
        "external_id": parish.external_id,
        "name": parish.name,
        "address": parish.address,
        "city": parish.city,
        "state": parish.state,
        "postal_code": parish.postal_code,
        "latitude": parish.latitude,
        "longitude": parish.longitude,
        "phone": parish.phone,
        "website": parish.website,
        "diocese": parish.diocese,
        "source_key": parish.source.key if parish.source else None,
        "source_name": parish.source.name if parish.source else parish.diocese,
        "timezone": timezone_name,
        "source_url": parish.source_url,
        "last_seen_at": _iso(parish.last_seen_at),
        "last_checked_at": _iso(max(verified)) if verified else _iso(parish.last_seen_at),
        "entries": [_entry_payload(entry) for entry in parish.entries],
        "overrides": [_override_payload(item) for item in parish.overrides],
    }


def _coverage_payload(db) -> dict:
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
    return {
        "target_per_state": TARGET_PARISHES_PER_STATE,
        "target_states": len(US_STATES),
        "states_covered": len(covered),
        "states_meeting_target": len(meeting),
        "missing_states": sorted(set(US_STATES) - set(covered)),
        "under_target": [
            {
                "state": state,
                "timed_parishes": timed_counts.get(state, 0),
                "needed": TARGET_PARISHES_PER_STATE - timed_counts.get(state, 0),
            }
            for state in US_STATES
            if timed_counts.get(state, 0) < TARGET_PARISHES_PER_STATE
        ],
        "parish_counts": {state: all_counts[state] for state in sorted(all_counts)},
        "timed_parish_counts": {
            state: timed_counts[state] for state in sorted(timed_counts)
        },
    }


def _write_json(path: Path, payload) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )


def _copy_assets(out: Path, stamp: str) -> None:
    for name in ("app.js", "styles.css", "icon.svg", "icon-192.png", "icon-512.png"):
        shutil.copy2(STATIC_DIR / name, out / name)

    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    replacements = {
        'href="/manifest.webmanifest"': 'href="manifest.webmanifest"',
        'href="/icon.svg"': 'href="icon.svg"',
        'href="/icon-192.png"': 'href="icon-192.png"',
        'href="/styles.css"': 'href="styles.css"',
        '<script src="/app.js"></script>': (
            '<script>window.PARISH_FINDER_STATIC = { dataBase: "data/" };</script>\n'
            '  <script src="app.js"></script>'
        ),
    }
    for old, new in replacements.items():
        if old not in html:
            raise SystemExit(f"Unexpected index.html content: {old!r}")
        html = html.replace(old, new)
    (out / "index.html").write_text(html, encoding="utf-8")

    manifest = json.loads(
        (STATIC_DIR / "manifest.webmanifest").read_text(encoding="utf-8")
    )
    manifest["start_url"] = "./"
    manifest["scope"] = "./"
    for icon in manifest["icons"]:
        icon["src"] = icon["src"].lstrip("/")
    (out / "manifest.webmanifest").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    sw = (STATIC_DIR / "sw.js").read_text(encoding="utf-8")
    sw = sw.replace(
        "const CACHE_NAME = 'parish-finder-v3';",
        f"const CACHE_NAME = 'parish-finder-static-{stamp}';",
    )
    shell = (
        "  '/', '/index.html', '/styles.css', '/app.js', '/manifest.webmanifest',\n"
        "  '/icon.svg', '/icon-192.png', '/icon-512.png',"
    )
    if shell not in sw:
        raise SystemExit("Unexpected sw.js APP_SHELL block")
    sw = sw.replace(
        shell,
        "  './', './index.html', './styles.css', './app.js', './manifest.webmanifest',\n"
        "  './icon.svg', './icon-192.png', './icon-512.png',\n"
        "  './data/parishes.json', './data/sources.json',\n"
        "  './data/coverage.json', './data/places.json',",
    )
    (out / "sw.js").write_text(sw, encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="docs", help="Output directory (default: docs)")
    args = parser.parse_args()

    out = (Path.cwd() / args.out).resolve()
    (out / "data").mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")

    db = SessionLocal()
    try:
        parishes = db.scalars(select(Parish).order_by(Parish.id)).all()
        sources = db.execute(
            select(Source, func.count(Parish.id).label("parish_count"))
            .outerjoin(Parish, Parish.source_id == Source.id)
            .where(Source.enabled.is_(True))
            .group_by(Source.id)
            .order_by(Source.key)
        ).all()
        source_payload = [
            {
                "key": source.key,
                "name": source.name,
                "state": source.state,
                "enabled": source.enabled,
                "verified": source.verified,
                "parish_count": parish_count,
                "last_success_at": _iso(source.last_success_at),
            }
            for source, parish_count in sources
        ]
        entry_count = db.scalar(select(func.count(ScheduleEntry.id))) or 0
        override_count = db.scalar(select(func.count(DateOverride.id))) or 0
        payloads = {
            "parishes.json": [_parish_payload(parish) for parish in parishes],
            "sources.json": source_payload,
            "coverage.json": _coverage_payload(db),
            "places.json": [
                {
                    "label": place.label,
                    "subtitle": place.subtitle,
                    "lat": place.lat,
                    "lon": place.lon,
                    "type": place.kind,
                }
                for place in PLACES
            ],
            "meta.json": {
                "generated_at": _iso(datetime.now(timezone.utc)),
                "parish_count": len(parishes),
                "entry_count": entry_count,
                "override_count": override_count,
                "source_count": len(source_payload),
            },
        }
        for name, payload in payloads.items():
            _write_json(out / "data" / name, payload)
    finally:
        db.close()

    _copy_assets(out, stamp)
    print(f"Static site written to {out}")
    for name, payload in payloads.items():
        size = (out / "data" / name).stat().st_size
        count = len(payload) if isinstance(payload, list) else 1
        print(f"  data/{name}: {count} records, {size:,} bytes")


if __name__ == "__main__":
    main()
