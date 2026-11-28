"""Tiny forward-only migration runner.

Alembic is the right choice for a deployed service; this keeps the single-file
SQLite development database upgradeable without an extra dependency. Every
change is additive and guarded so running it twice is harmless.
"""

from sqlalchemy import inspect, text

from . import models  # noqa: F401  (register tables on Base)
from .config import (
    DEFAULT_TIMEZONE,
    LEGACY_DIRECTORY_URL,
    LEGACY_DIOCESE_NAME,
    SCHEMA_VERSION,
)
from .db import Base, engine


def _table_exists(conn, table: str) -> bool:
    return inspect(conn).has_table(table)


def _column_exists(conn, table: str, column: str) -> bool:
    if not _table_exists(conn, table):
        return False
    return column in {item["name"] for item in inspect(conn).get_columns(table)}


def _current_version(conn) -> int:
    if not _table_exists(conn, "schema_meta"):
        return 0
    row = conn.execute(text("SELECT version FROM schema_meta LIMIT 1")).fetchone()
    return int(row[0]) if row else 0


def _upgrade_to_v2(conn) -> None:
    """Introduce multi-source support on a v1 database."""
    if not _table_exists(conn, "parishes"):
        return

    if not _column_exists(conn, "sources", "timezone"):
        conn.execute(text("ALTER TABLE sources ADD COLUMN timezone VARCHAR(64)"))
    if not _column_exists(conn, "parishes", "source_id"):
        conn.execute(text("ALTER TABLE parishes ADD COLUMN source_id INTEGER"))
    if not _column_exists(conn, "parishes", "timezone"):
        conn.execute(text("ALTER TABLE parishes ADD COLUMN timezone VARCHAR(64)"))
    if not _column_exists(conn, "scrape_runs", "source_key"):
        conn.execute(text("ALTER TABLE scrape_runs ADD COLUMN source_key VARCHAR(64)"))
    if not _column_exists(conn, "schedule_entries", "confidence"):
        conn.execute(
            text("ALTER TABLE schedule_entries ADD COLUMN confidence FLOAT DEFAULT 1.0")
        )

    # v1 stored bare diocesan place IDs. Namespace them so two dioceses can
    # never collide on the globally unique external_id column.
    conn.execute(
        text(
            "UPDATE parishes SET external_id = 'archmil:' || external_id "
            "WHERE external_id NOT LIKE '%:%'"
        )
    )

    conn.execute(
        text(
            "INSERT INTO sources "
            "(key, name, url, adapter, place_adapter, state, timezone, enabled, verified, "
            "default_limit, failure_count, created_at, updated_at, notes) "
            "SELECT 'archmil', :name, :url, 'archmil_directory', 'archmil_place', "
            "'WI', :tz, true, true, 100, 0, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, :notes "
            "WHERE NOT EXISTS (SELECT 1 FROM sources WHERE key = 'archmil')"
        ),
        {
            "name": LEGACY_DIOCESE_NAME,
            "url": LEGACY_DIRECTORY_URL,
            "notes": "Migrated from the original single-diocese database.",
            "tz": DEFAULT_TIMEZONE,
        },
    )
    source_id = conn.execute(
        text("SELECT id FROM sources WHERE key = 'archmil'")
    ).scalar_one()
    conn.execute(
        text("UPDATE parishes SET source_id = :sid WHERE source_id IS NULL"),
        {"sid": source_id},
    )
    conn.execute(
        text("UPDATE scrape_runs SET source_key = 'archmil' WHERE source_key IS NULL")
    )
    conn.execute(
        text("UPDATE parishes SET timezone = :tz WHERE timezone IS NULL"),
        {"tz": DEFAULT_TIMEZONE},
    )
    conn.execute(
        text("UPDATE schedule_entries SET confidence = 1.0 WHERE confidence IS NULL")
    )


def upgrade() -> None:
    # create_all also creates the new tables on a fresh database.
    Base.metadata.create_all(bind=engine)

    with engine.begin() as conn:
        conn.execute(
            text("CREATE TABLE IF NOT EXISTS schema_meta (version INTEGER NOT NULL)")
        )
        version = _current_version(conn)
        if version >= SCHEMA_VERSION:
            return
        if version < 2:
            _upgrade_to_v2(conn)
        conn.execute(text("DELETE FROM schema_meta"))
        conn.execute(
            text("INSERT INTO schema_meta (version) VALUES (:version)"),
            {"version": SCHEMA_VERSION},
        )
