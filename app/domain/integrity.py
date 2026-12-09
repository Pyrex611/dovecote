from __future__ import annotations

from decimal import Decimal

from app.domain.models import (
    IntegrityAlert,
    RaceRecord,
    RaceResultRow,
    TimerTimeline,
)


def detect_race_integrity_alerts(
    race: RaceRecord,
    results: list[RaceResultRow],
    timelines: dict[str, TimerTimeline],
    speed_anomaly_threshold_m_per_min: float = 2200.0,
) -> list[IntegrityAlert]:
    """Identify race-level integrity anomalies (implausible speeds, missing distances, unresolved epochs)."""
    alerts: list[IntegrityAlert] = []

    for entry in race.entries:
        dist = race.distances_m.get(entry.loft_id)
        if dist is None or dist <= Decimal("0"):
            alerts.append(
                IntegrityAlert(
                    code="MISSING_OR_INVALID_DISTANCE",
                    severity="WARNING",
                    timer_id=None,
                    race_id=race.race_id,
                    ring=entry.ring,
                    epoch_index=None,
                    seq=None,
                    message=f"Loft '{entry.loft_id}' for ring '{entry.ring}' lacks a positive distance.",
                )
            )

    for row in results:
        if row.speed_m_per_min > speed_anomaly_threshold_m_per_min:
            alerts.append(
                IntegrityAlert(
                    code="IMPLAUSIBLE_SPEED",
                    severity="CRITICAL",
                    timer_id=None,
                    race_id=race.race_id,
                    ring=row.ring,
                    epoch_index=None,
                    seq=None,
                    message=(
                        f"Ring '{row.ring}' recorded implausible speed "
                        f"{row.speed_m_per_min:.2f} m/min (threshold {speed_anomaly_threshold_m_per_min:.2f})."
                    ),
                )
            )

    for timer_id, timeline in timelines.items():
        for arr in timeline.arrivals:
            if arr.race_id == race.race_id and not arr.resolved:
                next_bound = timeline.next_resolved_power_on_time.get(arr.epoch_index)
                if next_bound is None or next_bound > race.release_at:
                    alerts.append(
                        IntegrityAlert(
                            code="UNRESOLVED_ARRIVAL_PENDING_CLOCK_CHECK",
                            severity="WARNING",
                            timer_id=timer_id,
                            race_id=race.race_id,
                            ring=arr.ring,
                            epoch_index=arr.epoch_index,
                            seq=arr.seq,
                            message=(
                                f"Arrival seq={arr.seq} on timer '{timer_id}' for ring '{arr.ring}' "
                                f"is awaiting clock_check in epoch {arr.epoch_index}."
                            ),
                        )
                    )

    return alerts