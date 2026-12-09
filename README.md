# Carrier Pigeon Club — Season Timing & Integrity System

An offline-first, multi-arch (`amd64` & `arm64`) race scoring, clock reconstruction, and cheating-detection service for a carrier pigeon club.

## Quick Start (Docker Compose — Reviewer Flow)

Requires only Docker & Docker Compose (zero API keys, zero cloud dependencies):

```bash
docker compose up --build -d
```

Services started:
- **`db`**: Standalone `postgres:16-alpine` with persistent named volume `pgdata`.
- **`app`**: FastAPI scoring & ingestion service on `http://localhost:8000` (Dashboard at `/`, OpenAPI at `/docs`, Health at `/health`).
- **`simulator`**: Autonomous timer simulator continuously emitting season races, out-of-order batches, power outages, ring replacements, and a suspicious timer over HTTP `POST /events`.

### Verify Everything in 60 Seconds (with Docker running)

```bash
# 1. Run unit & integration suite inside app container
docker compose exec app pytest

# 2. Run end-to-end HTTP crash & edge scenario verification against live stack
docker compose exec app python scripts/verify_scenarios.py --base-url http://localhost:8000

# 3. Verify persistence across docker compose down -> up
bash scripts/verify_persistence.sh