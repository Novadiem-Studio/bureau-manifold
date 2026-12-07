# Run 2b — Idempotent chat webhook bridge, `health_probes` + host telemetry API, and `pyjwt` OAuth gate

Phase: Milestone 2 — Intake, External Bridge, Web Console & Ops
Status: next — unblocked (2a merged `926b9bb`)
Size: M (3 chunks)
Depends on: 2a
Workflow & Plan: `execute-plan` on `docs/plans/todo/03-webhook-ops-and-auth.md`

## Why this run exists
Completes the Milestone 2 backend API surface before the Next.js `web/` console (`2c`) builds against `/v1/*`: adds HMAC-verified idempotent chat webhook callbacks (`AC-6`), generic `health_probes` execution + host/worker telemetry (`AC-7`), and `pyjwt` OAuth/JWT bearer verification.

## Scope — chunks C1–C3
- **C1** `migrations/0002_webhook_deliveries_and_probe_runs.sql` (`bigint` identity PKs, zero SQL functions/triggers/searchable JSONB) + `src/bureau/services/webhooks.py` + `POST /v1/webhooks/inbound` + `WebhookNotifier` outbound checkpoint card protocol (`AC-6`).
- **C2** `bureau.health_probes` / `health_probe_results` repository methods, `src/bureau/rules/probes.py`, `httpx2` probe runner, and `GET /v1/ops/telemetry` + `/v1/ops/probes` (`AC-7`).
- **C3** `src/bureau/api/auth.py` (`pyjwt==2.15.1` + `cryptography==50.0.2`) protecting `/v1/*` and authenticated MCP calls with sanitized `401` responses.

## Acceptance criteria owned
`AC-6` and backend half of `AC-7`.

## Out of scope
Next.js `16.4.6` `web/` frontend (`2c`) and Milestone 3 planning/risk workflows (`3a`, `3b`).

## Exit criteria
- Concurrent replay of identical signed webhook deliveries (`checkpoint_decide` and `run_message`) applies at most once.
- Auth-enabled tests prove unauthenticated `/v1/ops/*` and `/v1/runs` calls return fixed `401` responses.
- `ruff`, `mypy --strict`, and `pytest` pass on Postgres 17 CI.

## Run log
_(Populated by The Envoy and the run's Delegate at adoption and close-out.)_
