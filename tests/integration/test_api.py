from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


def _make_client(tmp_path: Path) -> TestClient:
    db_file = tmp_path / "test_club.db"
    settings = Settings(
        database_url=f"sqlite:///{db_file}",
        log_level="WARNING",
        speed_anomaly_threshold_m_per_min=2200.0,
        clock_check_tolerance_seconds=2.0,
    )
    return TestClient(create_app(settings=settings))


def test_arbitrary_event_order_concurrency_and_conflicts(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        # 1. Send ring replacement, arrival, clock_check, power_on, and race in reverse order
        events = [
            {"type": "ring_replaced", "old_ring": "R-OLD", "new_ring": "R-MID"},
            {"type": "ring_replaced", "old_ring": "R-MID", "new_ring": "R-NEW"},
            {
                "type": "clock_check",
                "timer_id": "T1",
                "seq": 3,
                "clock": "1970-01-01T02:00:00Z",
                "true_time": "2026-06-01T09:00:00Z",
            },
            {
                "type": "arrival",
                "timer_id": "T1",
                "seq": 2,
                "race_id": "RACE-1",
                "ring": "R-NEW",
                "clock": "1970-01-01T01:30:00Z",  # true_time = 08:30Z (90m)
            },
            {
                "type": "power_on",
                "timer_id": "T1",
                "seq": 1,
                "clock": "1970-01-01T00:00:00Z",
            },
            {
                "type": "race",
                "race_id": "RACE-1",
                "release_at": "2026-06-01T07:00:00Z",
                "entries": [{"ring": "R-OLD", "loft_id": "LOFT-A"}],
                "distances_m": {"LOFT-A": 90000},
            },
        ]

        for ev in events:
            res = client.post("/events", json=ev)
            assert res.status_code == 200, res.text

        # 2. Concurrent identical retries must all return 200 without 500s
        retry_payload = {
            "type": "race",
            "race_id": "RACE-1",
            "release_at": "2026-06-01T07:00:00+00:00",
            "entries": [{"ring": "R-OLD", "loft_id": "LOFT-A"}],
            "distances_m": {"LOFT-A": 90000.0},
        }
        with ThreadPoolExecutor(max_workers=6) as pool:
            responses = list(
                pool.map(lambda _: client.post("/events", json=retry_payload), range(12))
            )
        assert all(r.status_code == 200 for r in responses)

        # 3. Conflicting mutation on existing (timer_id, seq) returns 409
        conflict_res = client.post(
            "/events",
            json={
                "type": "arrival",
                "timer_id": "T1",
                "seq": 2,
                "race_id": "RACE-1",
                "ring": "R-DIFFERENT",
                "clock": "1970-01-01T01:30:00Z",
            },
        )
        assert conflict_res.status_code == 409

        # 4. Results reflect original entry ring and 1000.00 m/min
        results_res = client.get("/races/RACE-1/results")
        assert results_res.status_code == 200
        assert results_res.json() == [{"ring": "R-OLD", "speed_m_per_min": 1000.0}]

        # 5. Missing race returns 404
        assert client.get("/races/NO-SUCH-RACE/results").status_code == 404


def test_boolean_and_invalid_payload_validation(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        bad = client.post(
            "/events",
            json={
                "type": "arrival",
                "timer_id": "T1",
                "seq": True,
                "race_id": "R1",
                "ring": "B1",
                "clock": "2026-06-01T08:00:00Z",
            },
        )
        assert bad.status_code == 422