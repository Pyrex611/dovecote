from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Settings:
    database_url: str
    log_level: str
    speed_anomaly_threshold_m_per_min: float
    clock_check_tolerance_seconds: float


def get_settings() -> Settings:
    return Settings(
        database_url=os.getenv("DATABASE_URL", "sqlite:///./local_pigeon_club.db"),
        log_level=os.getenv("LOG_LEVEL", "INFO"),
        speed_anomaly_threshold_m_per_min=float(
            os.getenv("SPEED_ANOMALY_THRESHOLD_M_PER_MIN", "2200.0")
        ),
        clock_check_tolerance_seconds=float(
            os.getenv("CLOCK_CHECK_TOLERANCE_SECONDS", "2.0")
        ),
    )