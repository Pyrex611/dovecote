from __future__ import annotations

from datetime import datetime, timedelta
from typing import Sequence

from app.domain.models import (
    ClockCheckSample,
    EpochStatus,
    IntegrityAlert,
    ResolvedArrival,
    TimerEpoch,
    TimerEventRecord,
    TimerTimeline,
)


def reconstruct_timer_timeline(
    timer_id: str,
    events: Sequence[TimerEventRecord],
    tolerance_seconds: float = 2.0,
) -> TimerTimeline:
    """Reconstruct power epochs and true arrival timestamps for one timer.

    Rules:
    - Events are ordered strictly by `seq ASC`.
    - Epoch 0 (before first `power_on`) runs at accurate UTC (`offset = 0`).
    - Epoch k >= 1 (`[power_on_k.seq, power_on_{k+1}.seq)`) derives offset from
      `clock_check` events inside Epoch k.
    - If multiple `clock_check`s inside an epoch disagree beyond `tolerance_seconds`,
      an integrity alert is emitted and arrivals select the check nearest in `seq`.
    """
    ordered = sorted(events, key=lambda e: e.seq)
    tolerance = timedelta(seconds=tolerance_seconds)

    raw_epochs: list[tuple[TimerEventRecord | None, list[TimerEventRecord]]] = []
    current_power_on: TimerEventRecord | None = None
    current_events: list[TimerEventRecord] = []

    for ev in ordered:
        if ev.event_type == "power_on":
            raw_epochs.append((current_power_on, current_events))
            current_power_on = ev
            current_events = [ev]
        else:
            current_events.append(ev)
    raw_epochs.append((current_power_on, current_events))

    epochs: list[TimerEpoch] = []
    arrivals: list[ResolvedArrival] = []
    alerts: list[IntegrityAlert] = []
    total_epochs = len(raw_epochs)

    for idx, (power_on_ev, ep_events) in enumerate(raw_epochs):
        # 1. Detect backward clock jumps inside the same epoch
        prev_clock: datetime | None = None
        for ev in ep_events:
            if prev_clock is not None and ev.clock < prev_clock:
                alerts.append(
                    IntegrityAlert(
                        code="NON_MONOTONIC_CLOCK",
                        severity="CRITICAL",
                        timer_id=timer_id,
                        race_id=ev.race_id,
                        ring=ev.ring,
                        epoch_index=idx,
                        seq=ev.seq,
                        message=(
                            f"Timer clock moved backward from {prev_clock.isoformat()} "
                            f"to {ev.clock.isoformat()} at seq={ev.seq} inside epoch {idx}."
                        ),
                    )
                )
            prev_clock = ev.clock

        # 2. Collect clock checks in this epoch
        checks: list[ClockCheckSample] = []
        for ev in ep_events:
            if ev.event_type == "clock_check" and ev.true_time is not None:
                checks.append(
                    ClockCheckSample(
                        seq=ev.seq,
                        clock=ev.clock,
                        true_time=ev.true_time,
                        offset=ev.true_time - ev.clock,
                    )
                )

        # 3. Determine epoch status & offset resolution
        status: EpochStatus
        resolved_power_on_time: datetime | None = None

        if idx == 0:
            status = "RESOLVED"
            for chk in checks:
                if abs(chk.offset) > tolerance:
                    alerts.append(
                        IntegrityAlert(
                            code="PRE_OUTAGE_CLOCK_MISMATCH",
                            severity="CRITICAL",
                            timer_id=timer_id,
                            race_id=None,
                            ring=None,
                            epoch_index=idx,
                            seq=chk.seq,
                            message=(
                                f"Pre-outage clock_check at seq={chk.seq} differed by "
                                f"{chk.offset.total_seconds():.2f}s despite no prior power_on."
                            ),
                        )
                    )
            for ev in ep_events:
                if ev.event_type == "arrival":
                    arrivals.append(
                        ResolvedArrival(
                            timer_id=timer_id,
                            seq=ev.seq,
                            epoch_index=idx,
                            race_id=ev.race_id,
                            ring=ev.ring or "",
                            clock=ev.clock,
                            true_time=ev.clock,
                            resolved=True,
                        )
                    )
        else:
            if not checks:
                status = "UNRESOLVED"
                has_arrivals = any(e.event_type == "arrival" for e in ep_events)
                if has_arrivals and idx < total_epochs - 1:
                    alerts.append(
                        IntegrityAlert(
                            code="PERMANENTLY_UNRESOLVED_EPOCH",
                            severity="WARNING",
                            timer_id=timer_id,
                            race_id=None,
                            ring=None,
                            epoch_index=idx,
                            seq=power_on_ev.seq if power_on_ev else None,
                            message=(
                                f"Epoch {idx} had arrivals without a clock_check before "
                                f"the subsequent power_on."
                            ),
                        )
                    )
                for ev in ep_events:
                    if ev.event_type == "arrival":
                        arrivals.append(
                            ResolvedArrival(
                                timer_id=timer_id,
                                seq=ev.seq,
                                epoch_index=idx,
                                race_id=ev.race_id,
                                ring=ev.ring or "",
                                clock=ev.clock,
                                true_time=None,
                                resolved=False,
                            )
                        )
            else:
                offsets = [c.offset for c in checks]
                spread = max(offsets) - min(offsets)
                if spread > tolerance:
                    status = "CONFLICTED"
                    alerts.append(
                        IntegrityAlert(
                            code="CONFLICTING_CLOCK_CHECKS",
                            severity="CRITICAL",
                            timer_id=timer_id,
                            race_id=None,
                            ring=None,
                            epoch_index=idx,
                            seq=checks[-1].seq,
                            message=(
                                f"Multiple clock_check offsets in epoch {idx} diverged "
                                f"by {spread.total_seconds():.2f}s."
                            ),
                        )
                    )
                else:
                    status = "RESOLVED"

                if power_on_ev is not None and status == "RESOLVED":
                    nearest_for_pon = min(
                        checks, key=lambda c: (abs(c.seq - power_on_ev.seq), c.seq)
                    )
                    resolved_power_on_time = power_on_ev.clock + nearest_for_pon.offset

                for ev in ep_events:
                    if ev.event_type == "arrival":
                        nearest = min(
                            checks, key=lambda c: (abs(c.seq - ev.seq), c.seq)
                        )
                        arrivals.append(
                            ResolvedArrival(
                                timer_id=timer_id,
                                seq=ev.seq,
                                epoch_index=idx,
                                race_id=ev.race_id,
                                ring=ev.ring or "",
                                clock=ev.clock,
                                true_time=ev.clock + nearest.offset,
                                resolved=True,
                            )
                        )

        epochs.append(
            TimerEpoch(
                epoch_index=idx,
                power_on_seq=power_on_ev.seq if power_on_ev else None,
                power_on_clock=power_on_ev.clock if power_on_ev else None,
                status=status,
                checks=tuple(checks),
                resolved_power_on_time=resolved_power_on_time,
            )
        )

    # Propagate earliest cleanly resolved future power_on timestamp backwards
    # so unresolved prior epochs can be safely bounded against race.release_at.
    next_resolved: dict[int, datetime | None] = {}
    earliest_future: datetime | None = None
    for ep in reversed(epochs):
        next_resolved[ep.epoch_index] = earliest_future
        if ep.resolved_power_on_time is not None:
            if earliest_future is None or ep.resolved_power_on_time < earliest_future:
                earliest_future = ep.resolved_power_on_time

    return TimerTimeline(
        timer_id=timer_id,
        epochs=tuple(epochs),
        arrivals=tuple(arrivals),
        next_resolved_power_on_time=next_resolved,
        alerts=tuple(alerts),
    )