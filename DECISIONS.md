# Engineering Decisions & Scope Trade-offs

## 1. Tech Stack Selection
- **Python 3.12 + FastAPI + Pydantic v2:** Chosen for strict discriminated-union JSON validation, exact `Decimal` and UTC `datetime` ergonomics, built-in Swagger UI (`/docs`), and high iteration velocity within a 4-hour AI-driven development window.
- **PostgreSQL 16 + `psycopg` v3 (`[binary,pool]`):** Official multi-arch (`linux/amd64` + `linux/arm64`) Alpine image and prebuilt binary wheels for both architectures without C toolchain compilation.
- **Dual Repository Pattern (`PostgresClubRepository` + `SqliteClubRepository`):** Docker Compose always runs standalone PostgreSQL 16. Providing a parity-compatible SQLite adapter (`sqlite:///...`) allows zero-Docker local verification and fast `pytest` execution on restricted/low-spec machines where virtualization is unavailable.
- **Alternative Considered — Go (`chi` + `pgx`):** Strong static typing and concurrency, but slower schema/OpenAPI iteration and manual discriminated-union/Decimal marshaling within a 4-hour cap.

## 2. Club Arguments Scope ("Close One/Two Well")
- **Solved Deeply — Fastest Bird & Cheating Detection (`GET /analytics/integrity`):**
  - Uses protocol telemetry already recorded by timers to detect clock rollbacks (`clock` decreasing while `seq` increases inside an epoch), conflicting judge `clock_check` offsets, pre-outage offset mismatches, and physically implausible speeds (`> 2200 m/min`).
- **Solved — Bird Reliability & Lost Tracking (`GET /analytics/reliability`):**
  - Aggregates races entered, finished, lost, completion rate, and best/average speeds grouped by canonical bird identity across `ring_replaced` chains.
- **Intentionally Deferred (v1 Cut at 4-Hour Cap):**
  - **Weather correlation:** The club protocol includes no weather metrics or geographic coordinates (only scalar `distances_m`), and external weather APIs violate the offline/no-API-key constraint. Deferred to v2 (add optional `weather` metadata on `race` events).
  - **Heavy Frontend SPA:** Excluded per rubric; replaced with a zero-build single-file offline dashboard served at `GET /` plus OpenAPI at `/docs`.