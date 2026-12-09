from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable

from app.domain.models import (
    BirdReliabilityRow,
    RaceRecord,
    RaceResultRow,
    ResolvedArrival,
    TimerTimeline,
)
from app.domain.rings import RingEquivalenceIndex

_MICROSECONDS_PER_MINUTE = Decimal(60_000_000)
_TWO_PLACES = Decimal("0.01")


def _timedelta_microseconds(end: datetime, start: datetime) -> int:
    delta: timedelta = end - start
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


def compute_race_results(
    race: RaceRecord,
    timelines: dict[str, TimerTimeline],
    ring_index: RingEquivalenceIndex,
) -> list[RaceResultRow]:
    """Compute official fastest-first standings for a single race."""
    # Map (canonical_bird_id, timer_id) -> list[ResolvedArrival] sorted by seq ASC
    bird_timer_arrivals: dict[tuple[str, str], list[ResolvedArrival]] = defaultdict(list)

    for timer_id, timeline in timelines.items():
        for arr in timeline.arrivals:
            if arr.race_id != race.race_id:
                continue
            canonical_bird = ring_index.find(arr.ring)
            bird_timer_arrivals[(canonical_bird, timer_id)].append(arr)

    for key in bird_timer_arrivals:
        bird_timer_arrivals[key].sort(key=lambda a: a.seq)

    # Index which timers saw each canonical bird for this race
    timers_for_bird: dict[str, list[str]] = defaultdict(list)
    for canonical_bird, timer_id in bird_timer_arrivals:
        timers_for_bird[canonical_bird].append(timer_id)

    scored_rows: list[tuple[Decimal, datetime, str, Decimal]] = []

    for entry in race.entries:
        distance_m = race.distances_m.get(entry.loft_id)
        if distance_m is None or distance_m <= Decimal("0"):
            continue

        canonical_bird = ring_index.find(entry.ring)
        candidate_times: list[datetime] = []
        blocked_by_unresolved = False

        for timer_id in timers_for_bird.get(canonical_bird, ()):
            timeline = timelines[timer_id]
            arrivals = bird_timer_arrivals[(canonical_bird, timer_id)]

            for arr in arrivals:
                if not arr.resolved or arr.true_time is None:
                    next_bound = timeline.next_resolved_power_on_time.get(arr.epoch_index)
                    if next_bound is not None and next_bound <= race.release_at:
                        # Provably pre-release event
                        continue
                    blocked_by_unresolved = True
                    break

                if arr.true_time > race.release_at:
                    candidate_times.append(arr.true_time)
                    break

        if blocked_by_unresolved or not candidate_times:
            continue

        first_arrival = min(candidate_times)
        delta_us = _timedelta_microseconds(first_arrival, race.release_at)
        if delta_us <= 0:
            continue

        exact_speed = (distance_m * _MICROSECONDS_PER_MINUTE) / Decimal(delta_us)
        rounded_speed = exact_speed.quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)
        scored_rows.append((exact_speed, first_arrival, entry.ring, rounded_speed))

    # Highest speed first; deterministic tie-breaker by earliest arrival then ring
    scored_rows.sort(key=lambda item: (-item[0], item[1], item[2]))

    return [
        RaceResultRow(ring=ring, speed_m_per_min=float(rounded_speed))
        for _, _, ring, rounded_speed in scored_rows
    ]


def compute_season_reliability(
    races: Iterable[RaceRecord],
    timelines: dict[str, TimerTimeline],
    ring_index: RingEquivalenceIndex,
) -> list[BirdReliabilityRow]:
    """Compute reliability & loss stats across all races grouped by canonical bird identity."""
    entered_races: dict[str, set[str]] = defaultdict(set)
    rings_seen: dict[str, set[str]] = defaultdict(set)
    speeds_by_bird: dict[str, list[float]] = defaultdict(list)

    for race in races:
        for entry in race.entries:
            cid = ring_index.find(entry.ring)
            entered_races[cid].add(race.race_id)
            rings_seen[cid].add(entry.ring)

        results = compute_race_results(race, timelines, ring_index)
        for row in results:
            cid = ring_index.find(row.ring)
            speeds_by_bird[cid].append(row.speed_m_per_min)

    # Also collect any linked replacement rings known in the index
    groups = ring_index.connected_groups()
    for cid in list(entered_races.keys()):
        for linked_ring in groups.get(cid, ()):
            rings_seen[cid].add(linked_ring)

    rows: list[BirdReliabilityRow] = []
    for cid, race_ids in entered_races.items():
        entered_count = len(race_ids)
        bird_speeds = speeds_by_bird.get(cid, [])
        finished_count = len(bird_speeds)
        lost_count = max(0, entered_count - finished_count)
        completion_rate = round(finished_count / entered_count, 4) if entered_count > 0 else 0.0
        best_speed = max(bird_speeds) if bird_speeds else None
        avg_speed = round(sum(bird_speeds) / len(bird_speeds), 2) if bird_speeds else None

        rows.append(
            BirdReliabilityRow(
                canonical_ring=cid,
                known_rings=tuple(sorted(rings_seen[cid])),
                races_entered=entered_count,
                races_finished=finished_count,
                races_lost=lost_count,
                completion_rate=completion_rate,
                best_speed_m_per_min=best_speed,
                avg_speed_m_per_min=avg_speed,
            )
        )

    rows.sort(
        key=lambda r: (
            -r.completion_rate,
            -r.races_finished,
            -(r.avg_speed_m_per_min or 0.0),
            r.canonical_ring,
        )
    )
    return rows