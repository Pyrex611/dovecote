from __future__ import annotations

import argparse
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx


def _post(client: httpx.Client, payload: dict, expected_status: int = 200) -> dict:
    resp = client.post("/events", json=payload, timeout=10.0)
    assert resp.status_code == expected_status, (
        f"Expected HTTP {expected_status}, got {resp.status_code}: {resp.text}"
    )
    return resp.json()


def run_scenarios(base_url: str) -> None:
    run_id = uuid.uuid4().hex[:8]
    race_main = f"verify-main-{run_id}"
    race_empty = f"verify-empty-{run_id}"
    t_a = f"verify-timer-a-{run_id}"
    t_b = f"verify-timer-b-{run_id}"

    with httpx.Client(base_url=base_url.rstrip("/")) as client:
        # 0. Health check
        health = client.get("/health", timeout=5.0)
        assert health.status_code == 200, f"Health check failed: {health.text}"

        # 1. Empty race returns [] and unknown race returns 404
        _post(
            client,
            {
                "type": "race",
                "race_id": race_empty,
                "release_at": "2026-06-10T06:00:00Z",
                "entries": [{"ring": f"NONE-{run_id}", "loft_id": "L1"}],
                "distances_m": {"L1": 50000},
            },
        )
        assert client.get(f"/races/{race_empty}/results").json() == []
        assert client.get(f"/races/unknown-{run_id}/results").status_code == 404

        # 2. Complex out-of-order crash scenario:
        # - Bird 1 (R1 -> R2 -> R3): enters under R1, arrives under R3 during power outage #2!
        # - Bird 2: pre-release visit + valid arrival + repeat arrival
        # - Bird 3: arrives in unresolved epoch -> withheld until clock_check arrives!
        # - Stray bird: unregistered -> ignored
        out_of_order_events = [
            # Multi-hop replacement arrived out-of-order
            {"type": "ring_replaced", "old_ring": f"B1-R2-{run_id}", "new_ring": f"B1-R3-{run_id}"},
            {"type": "ring_replaced", "old_ring": f"B1-R1-{run_id}", "new_ring": f"B1-R2-{run_id}"},
            # Arrival in Epoch 2 on t_a BEFORE power_on or clock_check
            {
                "type": "arrival",
                "timer_id": t_a,
                "seq": 6,
                "race_id": race_main,
                "ring": f"B1-R3-{run_id}",
                "clock": "1970-01-01T01:40:00Z",  # true = 08:40Z -> 100m -> 1200.00 m/min
            },
            # Power outage #2 on t_a
            {"type": "power_on", "timer_id": t_a, "seq": 5, "clock": "1970-01-01T00:00:00Z"},
            # Clock check for Epoch 2 sent BEFORE arrival seq 6? No, seq=7 after seq=6
            {
                "type": "clock_check",
                "timer_id": t_a,
                "seq": 7,
                "clock": "1970-01-01T02:00:00Z",
                "true_time": "2026-06-01T09:00:00Z",
            },
            # Epoch 1 on t_a (pre-release outage! Starts before Epoch 2 at 06:30Z -> safe)
            {"type": "power_on", "timer_id": t_a, "seq": 3, "clock": "1970-01-01T00:00:00Z"},
            {
                "type": "arrival",
                "timer_id": t_a,
                "seq": 4,
                "race_id": race_main,
                "ring": f"B1-R1-{run_id}",
                "clock": "1970-01-01T00:10:00Z",
            },
            # Epoch 0 on t_a: Bird 2 pre-release, valid arrival (80 min -> 1500.00), repeat, stray
            {
                "type": "arrival",
                "timer_id": t_a,
                "seq": 1,
                "race_id": race_main,
                "ring": f"B2-{run_id}",
                "clock": "2026-06-01T06:55:00Z",
            },
            {
                "type": "arrival",
                "timer_id": t_a,
                "seq": 2,
                "race_id": race_main,
                "ring": f"B2-{run_id}",
                "clock": "2026-06-01T08:20:00Z",
            },
            # Timer B: Bird 3 arrives during unresolved outage
            {"type": "power_on", "timer_id": t_b, "seq": 1, "clock": "1970-01-01T00:00:00Z"},
            {
                "type": "arrival",
                "timer_id": t_b,
                "seq": 2,
                "race_id": race_main,
                "ring": f"B3-{run_id}",
                "clock": "1970-01-01T00:50:00Z",
            },
            # Unregistered stray bird
            {
                "type": "arrival",
                "timer_id": t_b,
                "seq": 3,
                "race_id": race_main,
                "ring": f"STRAY-{run_id}",
                "clock": "1970-01-01T00:10:00Z",
            },
            # Race registered LAST!
            {
                "type": "race",
                "race_id": race_main,
                "release_at": "2026-06-01T07:00:00Z",
                "entries": [
                    {"ring": f"B1-R1-{run_id}", "loft_id": "L1"},
                    {"ring": f"B2-{run_id}", "loft_id": "L1"},
                    {"ring": f"B3-{run_id}", "loft_id": "L2"},
                ],
                "distances_m": {"L1": 120000, "L2": 150000},
            },
        ]

        for ev in out_of_order_events:
            _post(client, ev, 200)

        # Bird 3 must be withheld until clock_check arrives for t_b!
        before_check = client.get(f"/races/{race_main}/results").json()
        assert before_check == [
            {"ring": f"B2-{run_id}", "speed_m_per_min": 1500.0},
            {"ring": f"B1-R1-{run_id}", "speed_m_per_min": 1200.0},
        ], f"Unexpected pre-check results: {before_check}"

        # Now send delayed clock_check for t_b (true_time = 08:00Z at clock 01:00Z -> Bird 3 arrived 07:50Z = 50m -> 3000.00 m/min)
        _post(
            client,
            {
                "type": "clock_check",
                "timer_id": t_b,
                "seq": 4,
                "clock": "1970-01-01T01:00:00Z",
                "true_time": "2026-06-01T08:00:00Z",
            },
        )
        after_check = client.get(f"/races/{race_main}/results").json()
        assert after_check == [
            {"ring": f"B3-{run_id}", "speed_m_per_min": 3000.0},
            {"ring": f"B2-{run_id}", "speed_m_per_min": 1500.0},
            {"ring": f"B1-R1-{run_id}", "speed_m_per_min": 1200.0},
        ], f"Unexpected post-check results: {after_check}"

        # 3. Concurrent retry safety + conflict detection
        dup_event = out_of_order_events[2]
        with ThreadPoolExecutor(max_workers=5) as pool:
            statuses = list(
                pool.map(lambda _: client.post("/events", json=dup_event).status_code, range(10))
            )
        assert all(code == 200 for code in statuses), f"Concurrent retry failed: {statuses}"

        conflict = dict(dup_event)
        conflict["ring"] = "TAMPERED"
        assert client.post("/events", json=conflict).status_code == 409

        # 4. Integrity & Reliability analytics checks
        alerts = client.get("/analytics/integrity").json()
        assert any(a["code"] == "IMPLAUSIBLE_SPEED" and a["race_id"] == race_main for a in alerts)
        reliability = client.get("/analytics/reliability").json()
        assert len(reliability) > 0

    print(f"[PASS] All crash, ordering, clock-epoch, ring-chain, concurrency & analytics scenarios passed (run_id={run_id}).")


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Carrier Pigeon Club HTTP scenarios.")
    parser.add_argument("--base-url", default="http://localhost:8000", help="Target app URL")
    args = parser.parse_args()
    run_scenarios(args.base_url)
    return 0


if __name__ == "__main__":
    sys.exit(main())