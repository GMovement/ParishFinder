"""Curated one-parish-per-state coverage seeds.

These are official cathedral/parish or diocesan pages. They establish a
geographic coverage floor; schedule times are intentionally not fabricated.
See ``state_seeds.json`` for the sourced records.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class StateSeed:
    state: str
    name: str
    city: str
    address: str
    source_url: str
    latitude: float
    longitude: float
    diocese: str
    verification_notes: str = ""
    coordinate_source: str = ""


_DATA_FILE = Path(__file__).with_name("state_seeds.json")


def _load_seeds() -> tuple[StateSeed, ...]:
    if not _DATA_FILE.exists():
        return ()
    records = json.loads(_DATA_FILE.read_text(encoding="utf-8"))
    return tuple(StateSeed(**record) for record in records)


STATE_SEEDS: tuple[StateSeed, ...] = _load_seeds()
