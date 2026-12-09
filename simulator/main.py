from __future__ import annotations

import logging
import os
import random
import signal
import sys
import time
from datetime import datetime, timedelta, timezone

import httpx

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [simulator] %(message)s",
)
logger = logging.getLogger("simulator")

_STOP = False


def _handle_signal(signum, frame) -> None:
    global _STOP
    _STOP = True


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def wait_for_app(client: httpx.Client) -> None:
    attempt = 0
    while not _STOP:
        try:
            resp = client.get("/health", timeout=3.0)
            if resp.status_code == 200:
                logger.info("Connected to app backend (%s)", resp.json())
                return
        except httpx.HTTPError:
            pass
        attempt += 1
        sleep_s = min(5.0, 0.5 * attempt)
        logger.info("Waiting for app healthcheck (attempt %d)...", attempt)
        time.sleep(sleep_s)


def send_event(client: httpx.Client, event: dict) -> None:
    for attempt in range(6):
        try:
            resp = client.post("/events", json=event, timeout=5.0)
            if 200 <= resp.status_code < 300:
                return
            if resp.status_code == 409:
                logger.warning("409 Conflict skipped for event: %s", event)
                return
            logger.warning("Unexpected HTTP %s for event %s: %s", resp.status_code, event.get("type"), resp.text)
        except httpx.HTTPError as exc:
            logger.warning("HTTP error sending event (attempt %d): %s", attempt + 1, exc)
        time.sleep(min(4.0, 0.5 * (attempt + 1)))


def seed_baseline_season(client: httpx.Client) -> None:
    """Emit 3 deterministic showcase races (safe to replay idempotently across restarts).

    Covers:
    - Race 1: Standard race + pre-release noise + repeat entries + unregistered stray bird.
    - Race 2: Out-of-order batch + power outage reset + delayed clock_check + retry duplicate.
    - Race 3: Multi-hop ring replacement chain + suspicious clock-rollback cheating attempt.
    """
    existing = {r["race_id"] for r in client.get("/races", timeout=5.0).json()}
    if {
        "sim-race-2026-01",
        "sim-race-2026-02",
        "sim-race-2026-03",
    }.issubset(existing):
        logger.info("Baseline season races already persisted; skipping baseline seed.")
        return

    logger.info("Seeding baseline club season showcase races...")
    events: list[dict] = [
        # --- Race 1: Standard + pre-release + repeat + unregistered ---
        {
            "type": "race",
            "race_id": "sim-race-2026-01",
            "release_at": "2026-05-01T06:00:00Z",
            "entries": [
                {"ring": "SIM-UA-26-001", "loft_id": "sim-loft-north"},
                {"ring": "SIM-UA-26-002", "loft_id": "sim-loft-south"},
                {"ring": "SIM-UA-26-003", "loft_id": "sim-loft-north"},
            ],
            "distances_m": {"sim-loft-north": 120000, "sim-loft-south": 150000},
        },
        # Pre-release visit (must be ignored)
        {
            "type": "arrival",
            "timer_id": "sim-timer-north",
            "seq": 1,
            "race_id": "sim-race-2026-01",
            "ring": "SIM-UA-26-001",
            "clock": "2026-05-01T05:45:00Z",
        },
        # True arrival for SIM-UA-26-001 (100 min -> 1200.00 m/min)
        {
            "type": "arrival",
            "timer_id": "sim-timer-north",
            "seq": 2,
            "race_id": "sim-race-2026-01",
            "ring": "SIM-UA-26-001",
            "clock": "2026-05-01T07:40:00Z",
        },
        # Repeat entry (must be ignored)
        {
            "type": "arrival",
            "timer_id": "sim-timer-north",
            "seq": 3,
            "race_id": "sim-race-2026-01",
            "ring": "SIM-UA-26-001",
            "clock": "2026-05-01T07:55:00Z",
        },
        # Unregistered bird (accepted, excluded from results)
        {
            "type": "arrival",
            "timer_id": "sim-timer-north",
            "seq": 4,
            "race_id": "sim-race-2026-01",
            "ring": "SIM-STRAY-999",
            "clock": "2026-05-01T07:10:00Z",
        },
        # SIM-UA-26-002 arrives in 120 min (1250.00 m/min -> faster!)
        {
            "type": "arrival",
            "timer_id": "sim-timer-south",
            "seq": 1,
            "race_id": "sim-race-2026-01",
            "ring": "SIM-UA-26-002",
            "clock": "2026-05-01T08:00:00Z",
        },
        # --- Race 2: Power outage reset + delayed clock_check + out-of-order ---
        # Send arrival BEFORE power_on and BEFORE race event!
        {
            "type": "arrival",
            "timer_id": "sim-timer-south",
            "seq": 3,
            "race_id": "sim-race-2026-02",
            "ring": "SIM-UA-26-002",
            "clock": "1970-01-01T01:40:00Z",
        },
        {
            "type": "power_on",
            "timer_id": "sim-timer-south",
            "seq": 2,
            "clock": "1970-01-01T00:00:00Z",
        },
        {
            "type": "clock_check",
            "timer_id": "sim-timer-south",
            "seq": 4,
            "clock": "1970-01-01T02:00:00Z",
            "true_time": "2026-05-08T08:00:00Z",
        },
        {
            "type": "race",
            "race_id": "sim-race-2026-02",
            "release_at": "2026-05-08T06:00:00Z",
            "entries": [
                {"ring": "SIM-UA-26-001", "loft_id": "sim-loft-north"},
                {"ring": "SIM-UA-26-002", "loft_id": "sim-loft-south"},
            ],
            "distances_m": {"sim-loft-north": 120000, "sim-loft-south": 150000},
        },
        {
            "type": "arrival",
            "timer_id": "sim-timer-north",
            "seq": 5,
            "race_id": "sim-race-2026-02",
            "ring": "SIM-UA-26-001",
            "clock": "2026-05-08T07:30:00Z",
        },
        # --- Race 3: Ring replacement + cheating clock rollback on rogue loft ---
        {
            "type": "ring_replaced",
            "old_ring": "SIM-UA-26-003",
            "new_ring": "SIM-UA-26-003-R2",
        },
        {
            "type": "race",
            "race_id": "sim-race-2026-03",
            "release_at": "2026-05-15T06:00:00Z",
            "entries": [
                {"ring": "SIM-UA-26-003", "loft_id": "sim-loft-north"},
                {"ring": "SIM-UA-26-004", "loft_id": "sim-loft-rogue"},
            ],
            "distances_m": {"sim-loft-north": 120000, "sim-loft-rogue": 140000},
        },
        {
            "type": "arrival",
            "timer_id": "sim-timer-north",
            "seq": 6,
            "race_id": "sim-race-2026-03",
            "ring": "SIM-UA-26-003-R2",
            "clock": "2026-05-15T07:40:00Z",
        },
        # Rogue loft records an arrival, then clock rolls back backward in same epoch!
        {
            "type": "arrival",
            "timer_id": "sim-timer-rogue",
            "seq": 1,
            "race_id": "sim-race-2026-03",
            "ring": "SIM-STRAY-001",
            "clock": "2026-05-15T07:30:00Z",
        },
        {
            "type": "arrival",
            "timer_id": "sim-timer-rogue",
            "seq": 2,
            "race_id": "sim-race-2026-03",
            "ring": "SIM-UA-26-004",
            "clock": "2026-05-15T06:20:00Z",
        },
    ]

    for ev in events:
        send_event(client, ev)

    # Simulate an idempotent network retry
    send_event(client, events[1])
    logger.info("Baseline season showcase seeded.")


def run_live_loop(client: httpx.Client, interval_seconds: float) -> None:
    cursors = client.get("/timers/cursors", timeout=5.0).json().get("cursors", {})
    existing_races = [r["race_id"] for r in client.get("/races", timeout=5.0).json()]
    live_counter = sum(1 for r in existing_races if r.startswith("sim-race-live-")) + 1

    seq_north = int(cursors.get("sim-timer-north", 0))
    seq_south = int(cursors.get("sim-timer-south", 0))
    rng = random.Random(2026)

    while not _STOP:
        race_id = f"sim-race-live-{live_counter:03d}"
        release_dt = datetime.now(timezone.utc) - timedelta(hours=3)
        race_ev = {
            "type": "race",
            "race_id": race_id,
            "release_at": _iso(release_dt),
            "entries": [
                {"ring": "SIM-UA-26-001", "loft_id": "sim-loft-north"},
                {"ring": "SIM-UA-26-002", "loft_id": "sim-loft-south"},
            ],
            "distances_m": {"sim-loft-north": 120000, "sim-loft-south": 150000},
        }
        send_event(client, race_ev)

        seq_north += 1
        flight_n = rng.randint(85, 115)
        ev_n = {
            "type": "arrival",
            "timer_id": "sim-timer-north",
            "seq": seq_north,
            "race_id": race_id,
            "ring": "SIM-UA-26-001",
            "clock": _iso(release_dt + timedelta(minutes=flight_n)),
        }

        seq_south += 1
        flight_s = rng.randint(105, 135)
        # Note: sim-timer-south experienced a power outage in Race 2, so its hardware clock
        # stays shifted by the exact offset delta until another power_on occurs!
        south_offset = timedelta(days=(datetime(2026, 5, 8, 8, 0, tzinfo=timezone.utc) - datetime(1970, 1, 1, 2, 0, tzinfo=timezone.utc)).days,
                                 seconds=(datetime(2026, 5, 8, 8, 0, tzinfo=timezone.utc) - datetime(1970, 1, 1, 2, 0, tzinfo=timezone.utc)).seconds)
        ev_s = {
            "type": "arrival",
            "timer_id": "sim-timer-south",
            "seq": seq_south,
            "race_id": race_id,
            "ring": "SIM-UA-26-002",
            "clock": _iso((release_dt + timedelta(minutes=flight_s)) - south_offset),
        }

        # Randomly deliver out-of-order
        batch = [ev_n, ev_s]
        rng.shuffle(batch)
        for ev in batch:
            send_event(client, ev)

        logger.info("Simulated live race %s (north=%dm, south=%dm)", race_id, flight_n, flight_s)
        live_counter += 1

        # Interruptible sleep
        slept = 0.0
        while not _STOP and slept < interval_seconds:
            step = min(1.0, interval_seconds - slept)
            time.sleep(step)
            slept += step


def main() -> int:
    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    app_url = os.getenv("APP_URL", "http://localhost:8000").rstrip("/")
    interval_s = float(os.getenv("SIM_INTERVAL_SECONDS", "15.0"))

    with httpx.Client(base_url=app_url) as client:
        wait_for_app(client)
        if _STOP:
            return 0
        seed_baseline_season(client)
        if _STOP:
            return 0
        run_live_loop(client, interval_s)

    logger.info("Simulator shutting down cleanly.")
    return 0


if __name__ == "__main__":
    sys.exit(main())