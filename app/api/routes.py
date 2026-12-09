from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.api.schemas import (
    ArrivalEventPayload,
    BirdReliabilityResponseItem,
    ClockCheckEventPayload,
    EventIngestResponse,
    EventPayload,
    IntegrityAlertResponseItem,
    PowerOnEventPayload,
    RaceEventPayload,
    RaceResultResponseItem,
    RaceSummaryItem,
    RingReplacedEventPayload,
    TimerCursorsResponse,
)
from app.db.repository import ClubRepository, ConflictError
from app.domain.models import (
    RaceEntryRecord,
    RaceRecord,
    RingReplacementRecord,
    TimerEventRecord,
)
from app.services.club_service import ClubService, RaceNotFoundError

router = APIRouter()


def get_repository(request: Request) -> ClubRepository:
    return request.app.state.repo


def get_club_service(request: Request) -> ClubService:
    return request.app.state.service


@router.get("/health", tags=["system"])
def health(repo: ClubRepository = Depends(get_repository)) -> dict[str, str]:
    try:
        ok = repo.ping()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Database unreachable: {exc}",
        ) from exc
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database ping failed",
        )
    return {"status": "ok", "database": repo.backend_name}


@router.post("/events", response_model=EventIngestResponse, tags=["protocol"])
def post_event(
    payload: EventPayload,
    service: ClubService = Depends(get_club_service),
) -> EventIngestResponse:
    try:
        if isinstance(payload, RaceEventPayload):
            ingest_status = service.ingest_race(
                RaceRecord(
                    race_id=payload.race_id,
                    release_at=payload.release_at,
                    entries=tuple(
                        RaceEntryRecord(ring=e.ring, loft_id=e.loft_id)
                        for e in payload.entries
                    ),
                    distances_m=dict(payload.distances_m),
                )
            )
        elif isinstance(payload, ArrivalEventPayload):
            ingest_status = service.ingest_timer_event(
                TimerEventRecord(
                    timer_id=payload.timer_id,
                    seq=payload.seq,
                    event_type="arrival",
                    race_id=payload.race_id,
                    ring=payload.ring,
                    clock=payload.clock,
                )
            )
        elif isinstance(payload, PowerOnEventPayload):
            ingest_status = service.ingest_timer_event(
                TimerEventRecord(
                    timer_id=payload.timer_id,
                    seq=payload.seq,
                    event_type="power_on",
                    clock=payload.clock,
                )
            )
        elif isinstance(payload, ClockCheckEventPayload):
            ingest_status = service.ingest_timer_event(
                TimerEventRecord(
                    timer_id=payload.timer_id,
                    seq=payload.seq,
                    event_type="clock_check",
                    clock=payload.clock,
                    true_time=payload.true_time,
                )
            )
        elif isinstance(payload, RingReplacedEventPayload):
            ingest_status = service.ingest_ring_replacement(
                RingReplacementRecord(
                    old_ring=payload.old_ring,
                    new_ring=payload.new_ring,
                )
            )
        else:  # pragma: no cover
            raise HTTPException(status_code=400, detail="Unsupported event type")
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    return EventIngestResponse(
        status="accepted",
        deduplicated=(ingest_status == "duplicate"),
        type=payload.type,
    )


@router.get(
    "/races/{race_id}/results",
    response_model=list[RaceResultResponseItem],
    tags=["protocol"],
)
def get_race_results(
    race_id: str,
    service: ClubService = Depends(get_club_service),
) -> list[RaceResultResponseItem]:
    try:
        rows = service.get_race_results(race_id)
    except RaceNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    return [
        RaceResultResponseItem(ring=r.ring, speed_m_per_min=r.speed_m_per_min)
        for r in rows
    ]


@router.get("/races", response_model=list[RaceSummaryItem], tags=["club"])
def list_races(service: ClubService = Depends(get_club_service)) -> list[RaceSummaryItem]:
    return [
        RaceSummaryItem(
            race_id=r.race_id,
            release_at=r.release_at,
            entry_count=len(r.entries),
            loft_count=len(r.distances_m),
        )
        for r in service.list_races()
    ]


@router.get("/timers/cursors", response_model=TimerCursorsResponse, tags=["system"])
def get_timer_cursors(
    service: ClubService = Depends(get_club_service),
) -> TimerCursorsResponse:
    return TimerCursorsResponse(cursors=service.get_timer_cursors())


@router.get(
    "/analytics/integrity",
    response_model=list[IntegrityAlertResponseItem],
    tags=["analytics"],
)
def get_integrity_report(
    service: ClubService = Depends(get_club_service),
) -> list[IntegrityAlertResponseItem]:
    return [
        IntegrityAlertResponseItem(
            code=a.code,
            severity=a.severity,
            timer_id=a.timer_id,
            race_id=a.race_id,
            ring=a.ring,
            epoch_index=a.epoch_index,
            seq=a.seq,
            message=a.message,
        )
        for a in service.get_integrity_report()
    ]


@router.get(
    "/analytics/reliability",
    response_model=list[BirdReliabilityResponseItem],
    tags=["analytics"],
)
def get_reliability_report(
    service: ClubService = Depends(get_club_service),
) -> list[BirdReliabilityResponseItem]:
    return [
        BirdReliabilityResponseItem(
            canonical_ring=r.canonical_ring,
            known_rings=list(r.known_rings),
            races_entered=r.races_entered,
            races_finished=r.races_finished,
            races_lost=r.races_lost,
            completion_rate=r.completion_rate,
            best_speed_m_per_min=r.best_speed_m_per_min,
            avg_speed_m_per_min=r.avg_speed_m_per_min,
        )
        for r in service.get_reliability_report()
    ]