from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx


def _wait_ready(base_url: str, proc: subprocess.Popen) -> None:
    for _ in range(40):
        if proc.poll() is not None:
            raise RuntimeError(f"uvicorn exited prematurely with code {proc.returncode}")
        try:
            if httpx.get(f"{base_url}/health", timeout=1.0).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.25)
    raise RuntimeError("Timed out waiting for local uvicorn server")


def main() -> int:
    port = 18765
    base_url = f"http://127.0.0.1:{port}"

    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "persist_test.db"
        env = os.environ.copy()
        env["DATABASE_URL"] = f"sqlite:///{db_path}"

        cmd = [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ]

        print("1) Starting app instance #1...")
        proc1 = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            _wait_ready(base_url, proc1)
            httpx.post(
                f"{base_url}/events",
                json={
                    "type": "race",
                    "race_id": "persist-race-1",
                    "release_at": "2026-06-01T07:00:00Z",
                    "entries": [{"ring": "UA-PERSIST", "loft_id": "L1"}],
                    "distances_m": {"L1": 60000},
                },
                timeout=5.0,
            ).raise_for_status()
            httpx.post(
                f"{base_url}/events",
                json={
                    "type": "arrival",
                    "timer_id": "t-persist",
                    "seq": 1,
                    "race_id": "persist-race-1",
                    "ring": "UA-PERSIST",
                    "clock": "2026-06-01T08:00:00Z",
                },
                timeout=5.0,
            ).raise_for_status()
            expected = httpx.get(f"{base_url}/races/persist-race-1/results", timeout=5.0).json()
            assert expected == [{"ring": "UA-PERSIST", "speed_m_per_min": 1000.0}]
        finally:
            proc1.terminate()
            proc1.wait(timeout=10)

        print("2) Instance #1 stopped. Starting instance #2 against same database...")
        proc2 = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            _wait_ready(base_url, proc2)
            actual = httpx.get(f"{base_url}/races/persist-race-1/results", timeout=5.0).json()
            assert actual == expected, f"Persistence mismatch: {actual} != {expected}"
            cursors = httpx.get(f"{base_url}/timers/cursors", timeout=5.0).json()
            assert cursors["cursors"].get("t-persist") == 1
        finally:
            proc2.terminate()
            proc2.wait(timeout=10)

    print("[PASS] Local terminal restart persistence verified 100% (no Docker needed).")
    return 0


if __name__ == "__main__":
    sys.exit(main())