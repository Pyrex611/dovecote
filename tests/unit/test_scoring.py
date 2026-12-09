from datetime import datetime, timezone
from decimal import Decimal

from app.domain.clock import reconstruct_timer_timeline
from app.domain.models import (
    RaceEntryRecord,
    RaceRecord,
    RingReplacementRecord,
    TimerEventRecord,
)
from app.domain.rings import RingEquivalenceIndex
from app.domain.scoring import compute_race_results, compute_season_reliability


def _utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(timezone.utc)


def test_scoring_filters_prerelease_repeats_unregistered_and_links_rings() -> None:
    race = RaceRecord(
        race_id="r1",
        release_at=_utc("2026-06-01T07:00:00Z"),
        entries=(
            RaceEntryRecord(ring="UA-01", loft_id="L1"),
            RaceEntryRecord(ring="UA-02", loft_id="L2"),
        ),
        distances_m={"L1": Decimal("100000"), "L2": Decimal("150000")},
    )
    events = [
        # Pre-release & exact release time (must be ignored)
        TimerEventRecord("t1", 1, "arrival", _utc("2026-06-01T06:50:00Z"), "r1", "UA-01"),
        TimerEventRecord("t1", 2, "arrival", _utc("2026-06-01T07:00:00Z"), "r1", "UA-01"),
        # First valid arrival for UA-01 via replacement ring UA-01-NEW (80 min -> 1250.00)
        TimerEventRecord("t1", 3, "arrival", _utc("2026-06-01T08:20:00Z"), "r1", "UA-01-NEW"),
        # Repeat arrival (must be ignored)
        TimerEventRecord("t1", 4, "arrival", _utc("2026-06-01T08:30:00Z"), "r1", "UA-01"),
        # Unregistered stray bird (must be ignored)
        TimerEventRecord("t1", 5, "arrival", _utc("2026-06-01T07:30:00Z"), "r1", "STRAY"),
        # UA-02 arrives in 100 min -> 1500.00 m/min (fastest)
        TimerEventRecord("t2", 1, "arrival", _utc("2026-06-01T08:40:00Z"), "r1", "UA-02"),
    ]
    timelines = {
        "t1": reconstruct_timer_timeline("t1", [e for e in events if e.timer_id == "t1"]),
        "t2": reconstruct_timer_timeline("t2", [e for e in events if e.timer_id == "t2"]),
    }
    ring_index = RingEquivalenceIndex([RingReplacementRecord("UA-01", "UA-01-NEW")])

    results = compute_race_results(race, timelines, ring_index)
    assert [(r.ring, r.speed_m_per_min) for r in results] == [
        ("UA-02", 1500.0),
        ("UA-01", 1250.0),
    ]


def test_prerelease_unresolved_epoch_does_not_block_later_resolved_epoch() -> None:
    race = RaceRecord(
        race_id="r1",
        release_at=_utc("2026-06-01T07:00:00Z"),
        entries=(RaceEntryRecord(ring="UA-01", loft_id="L1"),),
        distances_m={"L1": Decimal("60000")},
    )
    # Epoch 1 is unresolved, BUT Epoch 2 starts at 06:30 UTC (before 07:00 release_at!)
    events = [
        TimerEventRecord("t1", 1, "power_on", _utc("1970-01-01T00:00:00Z")),
        TimerEventRecord("t1", 2, "arrival", _utc("1970-01-01T00:10:00Z"), "r1", "UA-01"),
        TimerEventRecord("t1", 3, "power_on", _utc("1970-01-01T00:00:00Z")),
        TimerEventRecord(
            "t1",
            4,
            "clock_check",
            _utc("1970-01-01T00:30:00Z"),
            true_time=_utc("2026-06-01T07:00:00Z"),
        ),
        # Arrival in Epoch 2 at 07:50 UTC -> 50 min -> 1200.00 m/min
        TimerEventRecord("t1", 5, "arrival", _utc("1970-01-01T01:20:00Z"), "r1", "UA-01"),
    ]
    timelines = {"t1": reconstruct_timer_timeline("t1", events)}
    results = compute_race_results(race, timelines, RingEquivalenceIndex())
    assert [(r.ring, r.speed_m_per_min) for r in results] == [("UA-01", 1200.0)]


def test_postrelease_unresolved_epoch_withholds_until_checked() -> None:
    race = RaceRecord(
        race_id="r1",
        release_at=_utc("2026-06-01T07:00:00Z"),
        entries=(RaceEntryRecord(ring="UA-01", loft_id="L1"),),
        distances_m={"L1": Decimal("60000")},
    )
    # Epoch 1 is unresolved and Epoch 2 started AFTER release_at (07:30)
    events = [
        TimerEventRecord("t1", 1, "power_on", _utc("1970-01-01T00:00:00Z")),
        TimerEventRecord("t1", 2, "arrival", _utc("1970-01-01T00:10:00Z"), "r1", "UA-01"),
        TimerEventRecord("t1", 3, "power_on", _utc("1970-01-01T00:00:00Z")),
        TimerEventRecord(
            "t1",
            4,
            "clock_check",
            _utc("1970-01-01T00:30:00Z"),
            true_time=_utc("2026-06-01T08:00:00Z"),
        ),
        TimerEventRecord("t1", 5, "arrival", _utc("1970-01-01T00:45:00Z"), "r1", "UA-01"),
    ]
    timelines = {"t1": reconstruct_timer_timeline("t1", events)}
    results = compute_race_results(race, timelines, RingEquivalenceIndex())
    assert results == []


def test_rounding_and_reliability_stats() -> None:
    race1 = RaceRecord(
        race_id="r1",
        release_at=_utc("2026-06-01T07:00:00Z"),
        entries=(
            RaceEntryRecord("A1", "L1"),
            RaceEntryRecord("B1", "L1"),
        ),
        distances_m={"L1": Decimal("10000")},
    )
    race2 = RaceRecord(
        race_id="r2",
        release_at=_utc("2026-06-08T07:00:00Z"),
        entries=(
            RaceEntryRecord("A2", "L1"),
            RaceEntryRecord("B1", "L1"),
        ),
        distances_m={"L1": Decimal("10000")},
    )
    events = [
        # A1 in r1: 8m 06s = 486s -> 10000 / 8.1 = 1234.5679... -> 1234.57
        TimerEventRecord("t1", 1, "arrival", _utc("2026-06-01T07:08:06Z"), "r1", "A1"),
        TimerEventRecord("t1", 2, "arrival", _utc("2026-06-08T07:10:00Z"), "r2", "A2"),
        # B1 never arrives in either race
    ]
    timelines = {"t1": reconstruct_timer_timeline("t1", events)}
    ring_index = RingEquivalenceIndex([RingReplacementRecord("A1", "A2")])

    r1_results = compute_race_results(race1, timelines, ring_index)
    assert [(r.ring, r.speed_m_per_min) for r in r1_results] == [("A1", 1234.57)]

    rel = compute_season_reliability([race1, race2], timelines, ring_index)
    by_bird = {row.canonical_ring: row for row in rel}
    assert by_bird["A1"].races_entered == 2
    assert by_bird["A1"].races_finished == 2
    assert by_bird["A1"].races_lost == 0
    assert by_bird["A1"].completion_rate == 1.0
    assert by_bird["B1"].races_entered == 2
    assert by_bird["B1"].races_lost == 2
    assert by_bird["B1"].completion_rate == 0.0