#!/usr/bin/env bash
set -euo pipefail

BASE_URL="${1:-http://localhost:8000}"

echo "=== 1. Running scenario verification against running Compose stack ==="
docker compose exec -T app python scripts/verify_scenarios.py --base-url http://localhost:8000

BEFORE="$(curl -sf "${BASE_URL}/races/sim-race-2026-01/results")"
echo "Results before restart: ${BEFORE}"

echo "=== 2. Running docker compose down -> up ==="
docker compose down
docker compose up -d

echo "=== 3. Waiting for app health ==="
for i in $(seq 1 30); do
  if curl -sf "${BASE_URL}/health" >/dev/null; then
    break
  fi
  sleep 2
done

AFTER="$(curl -sf "${BASE_URL}/races/sim-race-2026-01/results")"
echo "Results after restart: ${AFTER}"

if [ "${BEFORE}" != "${AFTER}" ]; then
  echo "[FAIL] Persisted race results changed after down/up!"
  exit 1
fi

echo "[PASS] Docker Compose persistence verified."