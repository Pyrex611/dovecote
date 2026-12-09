# AI Agent Instructions — Carrier Pigeon Club

This repository was developed using AI-assisted engineering with strict domain and architectural guardrails. Any AI coding agent working in this repository MUST obey these rules.

## 1. Core Protocol Invariants (DO NOT BREAK)
- `POST /events` accepts one JSON event per request (`race`, `arrival`, `power_on`, `clock_check`, `ring_replaced`) and returns `2xx` when accepted.
- Duplicate identical retries MUST return `200 OK` idempotently. Conflicting mutations for an existing identity (`race_id` or `(timer_id, seq)`) MUST return `409 Conflict`.
- `GET /races/{race_id}/results` MUST return a JSON list ordered fastest-first:
  `[{"ring": "<entry_ring>", "speed_m_per_min": 1234.56}]`.
- Output `ring` MUST match the ring recorded in `race.entries`, even when the bird arrived wearing a replacement ring linked via `ring_replaced`.
- `speed_m_per_min` is computed as `(distance_m / flight_minutes)` rounded to 2 decimal places (`ROUND_HALF_UP`).

## 2. Architectural Rules
- **Pure Domain Isolation:** Files under `app/domain/` MUST NEVER import `fastapi`, `pydantic`, `psycopg`, `sqlite3`, or perform I/O.
- **Immutable Raw Facts:** Never pre-bake `true_time` or `ring_replaced` resolutions onto raw rows at ingestion time. Events arrive in arbitrary order; always resolve dynamically from stored raw events.
- **Exact Math:** Never use IEEE-754 floats for timestamps or speed arithmetic. Use UTC `datetime`, exact integer microseconds, and `decimal.Decimal`.
- **Dual Persistence Parity:** `PostgresClubRepository` (Docker/Production) and `SqliteClubRepository` (no-Docker local testing) MUST stay behaviorally identical for idempotency, conflict hashing, and Decimal/UTC precision.

## 3. Verification Before Committing
Run the full local suite before every commit:
```bash
pytest
python scripts/verify_scenarios.py
```

## 4. Git Hygiene
- Make small, logical, un-squashed commits (`feat:`, `fix:`, `test:`, `docs:`, `chore:`).
- Never rewrite or squash commit history.
```

### `ASSUMPTIONS.md`
```markdown
# Domain Assumptions & Protocol Decisions

Where the specification left edge cases open (*"If something is missing, decide and write the assumptions yourself"*), this implementation adopts the following deterministic rules:

1. **Idempotency vs. Conflicting Re-use:**
   - Events are canonicalized (UTC timestamps normalized, `Decimal` values normalized, entries deduplicated) and SHA-256 hashed.
   - Exact retries for the same `race_id`, `(timer_id, seq)`, or `(old_ring, new_ring)` return `200 OK` without duplicating rows.
   - Sending a *different* payload for an already stored `race_id` or `(timer_id, seq)` returns `409 Conflict` and preserves the first accepted event.
2. **Pre-release & Zero-duration Arrivals:**
   - Only arrivals strictly after release (`true_arrival_time > release_at`) qualify. Visits at `<= release_at` are treated as pre-release loft activity (also preventing division by zero).
3. **Timer Clock Epochs (`power_on` & `clock_check`):**
   - Events for each `timer_id` are ordered by `seq ASC` (monotonically increasing, not assumed contiguous).
   - Epoch 0 (`seq` strictly before first `power_on`) runs at accurate UTC (`offset = 0`), per spec. If a `clock_check` during Epoch 0 shows `|true_time - clock| > 2s`, Epoch 0 keeps `offset = 0` per spec and emits a `PRE_OUTAGE_CLOCK_MISMATCH` integrity alert.
   - Epoch `k >= 1` spans `[power_on_k.seq, power_on_{k+1}.seq)`. Clock speed is exact `1x`, so any `clock_check` inside Epoch `k` (whether its `seq` is before or after an `arrival` in Epoch `k`) yields `offset = true_time - clock`.
   - If multiple `clock_check` events inside the same epoch diverge by `> 2s`, an integrity alert (`CONFLICTING_CLOCK_CHECKS`) is raised and each arrival uses the `clock_check` closest in `seq`.
4. **Unresolved Power Epochs & Upper-Bound Proof:**
   - If an epoch has a `power_on` and no `clock_check` yet, arrival true times in that epoch are unknown and never extrapolated from neighboring epochs.
   - Exception: if a *subsequent* epoch on the same timer has a resolved `power_on` timestamp `<= race.release_at`, every prior unresolved epoch strictly preceded `release_at` and therefore cannot affect race results.
   - Otherwise, if a bird's earliest arrival is in an unresolved post-release-capable epoch, that bird is withheld from official results until the missing `clock_check` arrives.
5. **Ring Replacement Graph (`ring_replaced`):**
   - Rings are never replaced mid-race per spec. `ring_replaced(old_ring, new_ring)` events form undirected equivalence classes via Disjoint-Set (Union-Find) so multi-hop chains (`A -> B -> C`), cycles, and out-of-order deliveries resolve symmetrically.
   - `GET /races/{race_id}/results` always outputs the exact `ring` string registered in `race.entries`.
6. **Optional `race_id` on Ambient Visits:**
   - While race arrivals include `race_id` per the protocol table, `POST /events` accepts `race_id: null` / omitted so non-race timer visits are stored cleanly without returning `422`. Race scoring filters strictly by `arrival.race_id == race_id`.
7. **Speed Rounding & Deterministic Ordering:**
   - Speed is computed in exact `Decimal` microsecond arithmetic: `(distance_m * 60_000_000) / delta_us`, sorted descending by *unrounded* speed (tie-breaking by earliest arrival time, then `ring` ascending), and formatted rounded to 2 decimal places using `ROUND_HALF_UP`.
8. **Missing Distance for an Entered Loft:**
   - If an entry's `loft_id` is absent from `distances_m`, the `race` event is still accepted (`200 OK`), and that unscorable entry is skipped during `/results` with a data integrity warning.