from app.scraping.normalize import (
    build_entries,
    classify_kind,
    parse_days,
    parse_time,
    parse_time_range,
)


def test_parse_time():
    assert parse_time("8:00 am.") == 480
    assert parse_time("5:15 pm.") == 1035
    assert parse_time("12:00 pm. — Español") == 720
    assert parse_time("12:10 am.") == 10
    assert parse_time("noon") == 720
    assert parse_time("nothing here") is None


def test_parse_time_range():
    assert parse_time_range("Adoration from 7 AM to 7 PM.") == (420, 1140)
    assert parse_time_range("4:30 pm to 5 pm") == (990, 1020)
    assert parse_time_range("no range") is None


def test_parse_days():
    assert parse_days("SUNDAY") == [6]
    assert parse_days("Mon") == [0]
    assert parse_days("MONDAY-FRIDAY") == [0, 1, 2, 3, 4]
    assert parse_days("Daily") == list(range(7))
    assert parse_days("Mon Fri") == [0, 4]
    assert parse_days("Weekdays") == [0, 1, 2, 3, 4]
    assert parse_days("???") == []


def test_classify_kind():
    assert classify_kind("Mass Times") == "mass"
    assert classify_kind("Confession") == "confession"
    assert classify_kind("Adoration") == "adoration"
    assert classify_kind("Holy Hour") == "adoration"
    assert classify_kind("Office") is None


def test_build_entries_uses_range_start_for_end():
    entries = build_entries(
        kind="adoration",
        day_label="THURSDAY",
        raw_text="7:00 am. — English",
        note="Adoration from 7 AM to 7 PM.",
        source_url="https://example.org/parish",
    )
    assert len(entries) == 1
    assert entries[0]["start_minutes"] == 420
    assert entries[0]["end_minutes"] == 1140
    assert entries[0]["language"] == "English"


def test_build_entries_ignores_unrelated_note_range():
    entries = build_entries(
        kind="confession",
        day_label="SUNDAY",
        raw_text="10:00 am. — English, español",
        note="Monday, Wednesday: 4:30 PM to 5 PM. Sunday: between the 10 AM and 12 PM Masses.",
        source_url="https://example.org/parish",
    )
    assert entries[0]["start_minutes"] == 600
    assert entries[0]["end_minutes"] is None
    assert entries[0]["language"] == "English, Español"
