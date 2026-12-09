from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, BeforeValidator, Field, model_validator


def _validate_non_empty_str(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("must be a string")
    stripped = value.strip()
    if not stripped:
        raise ValueError("must be a non-empty string")
    return stripped


def _validate_strict_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("must be an integer")
    return value


def _validate_utc_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
    else:
        raise ValueError("must be an ISO-8601 datetime string")
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _validate_positive_decimal(value: Any) -> Decimal:
    if isinstance(value, bool):
        raise ValueError("must be a positive number")
    try:
        dec = Decimal(str(value))
    except Exception as exc:
        raise ValueError("must be a valid number") from exc
    if not dec.is_finite() or dec <= Decimal("0"):
        raise ValueError("distance_m must be > 0")
    return dec


NonEmptyStr = Annotated[str, BeforeValidator(_validate_non_empty_str)]
StrictInt = Annotated[int, BeforeValidator(_validate_strict_int)]
UTCDatetime = Annotated[datetime, BeforeValidator(_validate_utc_datetime)]
PositiveDecimal = Annotated[Decimal, BeforeValidator(_validate_positive_decimal)]


class RaceEntryItem(BaseModel):
    ring: NonEmptyStr
    loft_id: NonEmptyStr


class RaceEventPayload(BaseModel):
    type: Literal["race"]
    race_id: NonEmptyStr
    release_at: UTCDatetime
    entries: list[RaceEntryItem]
    distances_m: dict[NonEmptyStr, PositiveDecimal]

    @model_validator(mode="after")
    def validate_unique_entry_lofts(self) -> RaceEventPayload:
        seen: dict[str, str] = {}
        for item in self.entries:
            prev_loft = seen.get(item.ring)
            if prev_loft is not None and prev_loft != item.loft_id:
                raise ValueError(
                    f"Ring '{item.ring}' cannot appear in multiple lofts within one race."
                )
            seen[item.ring] = item.loft_id
        return self


class ArrivalEventPayload(BaseModel):
    type: Literal["arrival"]
    timer_id: NonEmptyStr
    seq: StrictInt
    race_id: NonEmptyStr | None = None
    ring: NonEmptyStr
    clock: UTCDatetime


class PowerOnEventPayload(BaseModel):
    type: Literal["power_on"]
    timer_id: NonEmptyStr
    seq: StrictInt
    clock: UTCDatetime


class ClockCheckEventPayload(BaseModel):
    type: Literal["clock_check"]
    timer_id: NonEmptyStr
    seq: StrictInt
    clock: UTCDatetime
    true_time: UTCDatetime


class RingReplacedEventPayload(BaseModel):
    type: Literal["ring_replaced"]
    old_ring: NonEmptyStr
    new_ring: NonEmptyStr


EventPayload = Annotated[
    Union[
        RaceEventPayload,
        ArrivalEventPayload,
        PowerOnEventPayload,
        ClockCheckEventPayload,
        RingReplacedEventPayload,
    ],
    Field(discriminator="type"),
]


class EventIngestResponse(BaseModel):
    status: Literal["accepted"]
    deduplicated: bool
    type: str


class RaceResultResponseItem(BaseModel):
    ring: str
    speed_m_per_min: float


class RaceSummaryItem(BaseModel):
    race_id: str
    release_at: datetime
    entry_count: int
    loft_count: int


class IntegrityAlertResponseItem(BaseModel):
    code: str
    severity: str
    timer_id: str | None
    race_id: str | None
    ring: str | None
    epoch_index: int | None
    seq: int | None
    message: str


class BirdReliabilityResponseItem(BaseModel):
    canonical_ring: str
    known_rings: list[str]
    races_entered: int
    races_finished: int
    races_lost: int
    completion_rate: float
    best_speed_m_per_min: float | None
    avg_speed_m_per_min: float | None


class TimerCursorsResponse(BaseModel):
    cursors: dict[str, int]