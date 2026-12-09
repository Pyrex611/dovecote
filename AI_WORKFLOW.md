# AI-Driven Development Workflow Log

This document outlines how AI agents were orchestrated during the 4-hour build.

## 1. Spec-First & Adversarial Review Process
1. **Protocol De-scrambling:** Reconstructed copy-pasted protocol field sets (`race`, `arrival`, `power_on`, `clock_check`, `ring_replaced`) and isolated all edge cases before generating code.
2. **Adversarial Self-Review Prompts:** Challenged initial designs with failure scenarios:
   - *Catch 1 — Epoch Bounding Trap:* Early draft blocked valid Epoch 2 arrivals whenever Epoch 1 lacked a `clock_check`. Adversarial trace showed that if Epoch 2's resolved `power_on <= release_at`, Epoch 1 happened entirely pre-release and must NOT block Epoch 2.
   - *Catch 2 — JSON Float Drift on Retries:* Comparing raw JSON strings caused false `409 Conflict` when `10000` was retried as `10000.0` or `+00:00` as `Z`. Replaced with canonicalized normalized `Decimal` + UTC SHA-256 hashing.
   - *Catch 3 — `docker compose down && up` Simulator Collision:* A naive simulator starting at `seq=1` on every container boot would collide with persisted `(timer_id, seq)` rows on restart. Added `GET /timers/cursors` and deterministic baseline sequences so the simulator resumes seamlessly.
   - *Catch 4 — Query Scaling:* Avoided loading full-season timer arrivals on every `GET /races/{id}/results` call by fetching only race-scoped arrivals plus `power_on`/`clock_check` events for relevant timers.

## 2. Guardrails Used
- `AGENTS.md` pinned architectural boundaries (domain purity, no pre-baked `true_time`, exact `Decimal` math) so generated edits remained deterministic and testable.