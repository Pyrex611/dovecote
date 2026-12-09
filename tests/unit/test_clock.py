from datetime import datetime, timezone

from app.domain.clock import reconstruct_timer_timeline
from app.domain.models import TimerEventRecord


def _utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(timezone.utc)


def test_epoch_zero_and_multiple_power_outages() -> None:
    events = [
        # Deliberately passed unsorted to test seq sorting
        TimerEventRecord(
            timer_id="t1",
            seq=5,
            event_type="clock_check",
            clock=_utc("1970-01-01T00:30:00Z"),
            true_time=_utc("2026-06-01T10:30:00Z"),
        ),
        TimerEventRecord(
            timer_id="t1",
            seq=4,
            event_type="arrival",
            race_id="r1",
            ring="B2",
            clock=_utc("1970-01-01T00:15:00Z"),
        ),
        TimerEventRecord(
            timer_id="t1",
            seq=3,
            event_type="power_on",
            clock=_utc("1970-01-01T00:00:00Z"),
        ),
        TimerEventRecord(
            timer_id="t1",
            seq=2,
            event_type="arrival",
            race_id="r1",
            ring="B1",
            clock=_utc("2026-06-01T08:15:00Z"),
        ),
    ]

    timeline = reconstruct_timer_timeline("t1", events)
    assert len(timeline.epochs) == 2
    assert timeline.epochs[0].status == "RESOLVED"
    assert timeline.epochs[1].status == "RESOLVED"

    by_seq = {a.seq: a for a in timeline.arrivals}
    assert by_seq[2].resolved is True
    assert by_seq[2].true_time == _utc("2026-06-01T08:15:00Z")

    assert by_seq[4].resolved is True
    assert by_seq[4].true_time == _utc("2026-06-01T10:15:00Z")
    assert timeline.alerts == ()


def test_unresolved_epoch_never_guesses_offset() -> None:
    events = [
        TimerEventRecord(
            timer_id="t1",
            seq=10,
            event_type="power_on",
            clock=_utc("1970-01-01T00:00:00Z"),
        ),
        TimerEventRecord(
            timer_id="t1",
            seq=12,
            event_type="arrival",
            race_id="r1",
            ring="B1",
            clock=_utc("1970-01-01T01:00:00Z"),
        ),
    ]
    timeline = reconstruct_timer_timeline("t1", events)
    assert timeline.epochs[1].status == "UNRESOLVED"
    assert timeline.arrivals[0].resolved is False
    assert timeline.arrivals[0].true_time is None


def test_conflicting_checks_and_backward_clock_alert() -> None:
    events = [
        TimerEventRecord(
            timer_id="t1",
            seq=1,
            event_type="power_on",
            clock=_utc("1970-01-01T00:00:00Z"),
        ),
        TimerEventRecord(
            timer_id="t1",
            seq=2,
            event_type="clock_check",
            clock=_utc("1970-01-01T01:00:00Z"),
            true_time=_utc("2026-06-01T09:00:00Z"),
        ),
        TimerEventRecord(
            timer_id="t1",
            seq=3,
            event_type="arrival",
            race_id="r1",
            ring="B1",
            clock=_utc("1970-01-01T00:50:00Z"),  # rolled backward!
        ),
        TimerEventRecord(
            timer_id="t1",
            seq=4,
            event_type="clock_check",
            clock=_utc("1970-01-01T01:10:00Z"),
            true_time=_utc("2026-06-01T09:20:00Z"),  # shifted by +10m!
        ),
    ]
    timeline = reconstruct_timer_timeline("t1", events)
    codes = {a.code for a in timeline.alerts}
    assert "NON_MONOTONIC_CLOCK" in codes
    assert "CONFLICTING_CLOCK_CHECKS" in codes