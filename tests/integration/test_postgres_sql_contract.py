from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from app.db.repository import (
    MIGRATION_PATH,
    create_repository,
    hash_race_payload,
    hash_timer_event_payload,
)
from app.domain.models import RaceEntryRecord, RaceRecord, TimerEventRecord


def test_migration_sql_contains_required_constraints_and_indexes() -> None:
    sql = Path(MIGRATION_PATH).read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS races" in sql
    assert "CREATE TABLE IF NOT EXISTS timer_events" in sql
    assert "UNIQUE (timer_id, seq)" in sql
    assert "UNIQUE (old_ring, new_ring)" in sql
    assert "idx_timer_events_clock_ops" in sql


def test_canonical_hashing_ignores_numeric_and_tz_formatting_drift() -> None:
    r1 = RaceRecord(
        race_id="r1",
        release_at=datetime(2026, 6, 1, 7, 0, tzinfo=timezone.utc),
        entries=(RaceEntryRecord("B1", "L1"), RaceEntryRecord("A1", "L1")),
        distances_m={"L1": Decimal("10000")},
    )
    r2 = RaceRecord(
        race_id="r1",
        release_at=datetime(2026, 6, 1, 9, 0, tzinfo=timezone(offset=datetime(2026, 6, 1, 9, 0).astimezone().utcoffset() or timezone.utc.utcoffset(None)))
        if False
        else datetime.fromisoformat("2026-06-01T09:00:00+02:00"),
        entries=(RaceEntryRecord("A1", "L1"), RaceEntryRecord("B1", "L1"), RaceEntryRecord("A1", "L1")),
        distances_m={"L1": Decimal("10000.000")},
    )
    assert hash_race_payload(r1) == hash_race_payload(r2)

    t1 = TimerEventRecord(
        timer_id="T1",
        seq=5,
        event_type="clock_check",
        clock=datetime.fromisoformat("1970-01-01T00:00:00+00:00"),
        true_time=datetime.fromisoformat("2026-06-01T09:00:00+02:00"),
    )
    t2 = TimerEventRecord(
        timer_id="T1",
        seq=5,
        event_type="clock_check",
        clock=datetime(1970, 1, 1, 0, 0, tzinfo=timezone.utc),
        true_time=datetime(2026, 6, 1, 7, 0, tzinfo=timezone.utc),
    )
    assert hash_timer_event_payload(t1) == hash_timer_event_payload(t2)


def test_repository_factory_selects_postgres_and_sqlite() -> None:
    pg_repo = create_repository("postgresql://pigeon:pigeon@localhost:5432/pigeon_club")
    assert pg_repo.backend_name == "postgres"
    sq_repo = create_repository("sqlite:///:memory:")
    assert sq_repo.backend_name == "sqlite"