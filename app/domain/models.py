from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal


EventType = Literal["arrival", "power_on", "clock_check"]
EpochStatus = Literal["RESOLVED", "UNRESOLVED", "CONFLICTED"]


@dataclass(frozen=True, slots=True)
class RaceEntryRecord:
    ring: str
    loft_id: str


@dataclass(frozen=True, slots=True)
class RaceRecord:
    race_id: str
    release_at: datetime
    entries: tuple[RaceEntryRecord, ...]
    distances_m: dict[str, Decimal]


@dataclass(frozen=True, slots=True)
class TimerEventRecord:
    timer_id: str
    seq: int
    event_type: EventType
    clock: datetime
    race_id: str | None = None
    ring: str | None = None
    true_time: datetime | None = None


@dataclass(frozen=True, slots=True)
class RingReplacementRecord:
    old_ring: str
    new_ring: str


@dataclass(frozen=True, slots=True)
class ClockCheckSample:
    seq: int
    clock: datetime
    true_time: datetime
    offset: timedelta


@dataclass(frozen=True, slots=True)
class ResolvedArrival:
    timer_id: str
    seq: int
    epoch_index: int
    race_id: str | None
    ring: str
    clock: datetime
    true_time: datetime | None
    resolved: bool


@dataclass(frozen=True, slots=True)
class IntegrityAlert:
    code: str
    severity: Literal["WARNING", "CRITICAL"]
    timer_id: str | None
    race_id: str | None
    ring: str | None
    epoch_index: int | None
    seq: int | None
    message: str


@dataclass(frozen=True, slots=True)
class TimerEpoch:
    epoch_index: int
    power_on_seq: int | None
    power_on_clock: datetime | None
    status: EpochStatus
    checks: tuple[ClockCheckSample, ...]
    resolved_power_on_time: datetime | None


@dataclass(frozen=True, slots=True)
class TimerTimeline:
    timer_id: str
    epochs: tuple[TimerEpoch, ...]
    arrivals: tuple[ResolvedArrival, ...]
    next_resolved_power_on_time: dict[int, datetime | None]
    alerts: tuple[IntegrityAlert, ...]


@dataclass(frozen=True, slots=True)
class RaceResultRow:
    ring: str
    speed_m_per_min: float


@dataclass(frozen=True, slots=True)
class BirdReliabilityRow:
    canonical_ring: str
    known_rings: tuple[str, ...]
    races_entered: int
    races_finished: int
    races_lost: int
    completion_rate: float
    best_speed_m_per_min: float | None
    avg_speed_m_per_min: float | None