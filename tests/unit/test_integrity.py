from datetime import datetime, timezone
from decimal import Decimal

from app.domain.clock import reconstruct_timer_timeline
from app.domain.integrity import detect_race_integrity_alerts
from app.domain.models import RaceEntryRecord, RaceRecord, RaceResultRow, TimerEventRecord


def _utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(timezone.utc)


def test_detects_implausible_speed_and_missing_distance() -> None:
    race = RaceRecord(
        race_id="r1",
        release_at=_utc("2026-06-01T07:00:00Z"),
        entries=(
            RaceEntryRecord("UA-1", "L1"),
            RaceEntryRecord("UA-2", "L_MISSING"),
        ),
        distances_m={"L1": Decimal("100000")},
    )
    alerts = detect_race_integrity_alerts(
        race=race,
        results=[RaceResultRow(ring="UA-1", speed_m_per_min=3100.0)],
        timelines={
            "t1": reconstruct_timer_timeline(
                "t1",
                [
                    TimerEventRecord("t1", 1, "power_on", _utc("1970-01-01T00:00:00Z")),
                    TimerEventRecord("t1", 2, "arrival", _utc("1970-01-01T00:20:00Z"), "r1", "UA-1"),
                ],
            )
        },
        speed_anomaly_threshold_m_per_min=2200.0,
    )
    codes = {a.code for a in alerts}
    assert "IMPLAUSIBLE_SPEED" in codes
    assert "MISSING_OR_INVALID_DISTANCE" in codes
    assert "UNRESOLVED_ARRIVAL_PENDING_CLOCK_CHECK" in codes