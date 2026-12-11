# Plan 03 — Idempotent Chat Webhook Bridge, `health_probes` Ops API, and OAuth/JWT Gate

- **Campaign Run:** `2b`
- **Milestone / Criteria:** Milestone 2 (`AC-6`, backend half of `AC-7`)
- **Depends on:** `2a`
- **Primary Owner Domain:** Backend (`The Systemsmith`)

## 1. Objective
Implement the outbound/inbound chat notification webhook bridge (`AC-6`), the generic `health_probes` runner and host cgroup/worker/quota telemetry endpoints (`AC-7`), and opt-in `pyjwt` OAuth/JWT bearer verification protecting `/v1/*` and authenticated MCP calls.

## 2. Scope & Chunks
1. **C1 — Outbound & Idempotent Inbound Webhook Bridge (`Systemsmith`):**
   - Add migration `migrations/0002_webhook_deliveries_and_probe_runs.sql` (normalized `webhook_deliveries` deduplication table keyed by external `delivery_key`, plus `health_probe_results` history table; `bigint` identity PKs, zero SQL functions/triggers/searchable JSONB, updated catalog test).
   - Add `src/bureau/services/webhooks.py` and `POST /v1/webhooks/inbound` verifying HMAC-SHA256 signature header, deduplicating `delivery_key` atomically, resolving button callbacks (`checkpoint_decide`) and text replies (`run_message`) idempotently, and emitting outbound checkpoint cards via a `WebhookNotifier` protocol.
2. **C2 — Generic `health_probes` CRUD, Probe Runner & Host Telemetry (`Systemsmith`):**
   - Add repository methods for `bureau.health_probes` and `bureau.health_probe_results`, pure probe evaluation rules in `src/bureau/rules/probes.py`, HTTP probe executor using `httpx2`, and host/worker telemetry reader (`active_leases`, `open_checkpoints`, memory/CPU stats, spawn token totals) exposed at `GET /v1/ops/telemetry` and `/v1/ops/probes`.
3. **C3 — `pyjwt` OAuth/JWT Bearer Gate (`Systemsmith`):**
   - Add `src/bureau/api/auth.py` using `pyjwt==2.15.1` + `cryptography==50.0.2` (supporting HS256 / ES256 / RS256 verification when `BUREAU_AUTH_ISSUER` / `BUREAU_JWT_SECRET` or JWKS key is configured, and local dev loopback mode when unset), enforcing `401` with fixed sanitized error bodies across protected `/v1/*` routes and MCP.

## 3. Acceptance & Exit Criteria
- Replaying the exact same signed inbound webhook payload (`checkpoint_decide` or `run_message`) 5 times concurrently resolves the checkpoint or appends the command **at most once** (*red on duplicate command or job enqueue*).
- Unauthenticated requests to `/v1/ops/telemetry` and `/v1/runs` when auth is enabled return `401` without leaking configuration values.
- `ruff`, `mypy --strict`, and `pytest` pass on Postgres 17.
