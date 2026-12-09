from __future__ import annotations

from app.core.config import Settings
from app.db.repository import ClubRepository, IngestStatus
from app.domain.clock import reconstruct_timer_timeline
from app.domain.integrity import detect_race_integrity_alerts
from app.domain.models import (
    BirdReliabilityRow,
    IntegrityAlert,
    RaceRecord,
    RaceResultRow,
    RingReplacementRecord,
    TimerEventRecord,
    TimerTimeline,
)
from app.domain.rings import RingEquivalenceIndex
from app.domain.scoring import compute_race_results, compute_season_reliability


class RaceNotFoundError(Exception):
    pass


class ClubService:
    def __init__(self, repo: ClubRepository, settings: Settings) -> None:
        self._repo = repo
        self._settings = settings

    def ingest_race(self, race: RaceRecord) -> IngestStatus:
        return self._repo.ingest_race(race)

    def ingest_timer_event(self, event: TimerEventRecord) -> IngestStatus:
        return self._repo.ingest_timer_event(event)

    def ingest_ring_replacement(self, record: RingReplacementRecord) -> IngestStatus:
        return self._repo.ingest_ring_replacement(record)

    def get_race_results(self, race_id: str) -> list[RaceResultRow]:
        race = self._repo.get_race(race_id)
        if race is None:
            raise RaceNotFoundError(f"Race '{race_id}' not found.")

        events_by_timer = self._repo.get_events_for_race_scoring(race_id)
        timelines = self._build_timelines(events_by_timer)
        ring_index = RingEquivalenceIndex(self._repo.get_all_ring_replacements())
        return compute_race_results(race, timelines, ring_index)

    def list_races(self) -> list[RaceRecord]:
        return self._repo.list_races()

    def get_timer_cursors(self) -> dict[str, int]:
        return self._repo.get_timer_cursors()

    def get_integrity_report(self) -> list[IntegrityAlert]:
        races = self._repo.list_races()
        events_by_timer = self._repo.get_all_timer_events()
        timelines = self._build_timelines(events_by_timer)
        ring_index = RingEquivalenceIndex(self._repo.get_all_ring_replacements())

        alerts: list[IntegrityAlert] = []
        for timeline in timelines.values():
            alerts.extend(timeline.alerts)

        for race in races:
            results = compute_race_results(race, timelines, ring_index)
            alerts.extend(
                detect_race_integrity_alerts(
                    race=race,
                    results=results,
                    timelines=timelines,
                    speed_anomaly_threshold_m_per_min=self._settings.speed_anomaly_threshold_m_per_min,
                )
            )
        return alerts

    def get_reliability_report(self) -> list[BirdReliabilityRow]:
        races = self._repo.list_races()
        events_by_timer = self._repo.get_all_timer_events()
        timelines = self._build_timelines(events_by_timer)
        ring_index = RingEquivalenceIndex(self._repo.get_all_ring_replacements())
        return compute_season_reliability(races, timelines, ring_index)

    def _build_timelines(
        self, events_by_timer: dict[str, list[TimerEventRecord]]
    ) -> dict[str, TimerTimeline]:
        return {
            timer_id: reconstruct_timer_timeline(
                timer_id=timer_id,
                events=events,
                tolerance_seconds=self._settings.clock_check_tolerance_seconds,
            )
            for timer_id, events in events_by_timer.items()
        }