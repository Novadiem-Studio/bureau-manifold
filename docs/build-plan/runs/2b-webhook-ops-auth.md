# Run 2b — Idempotent chat webhook bridge, `health_probes` + host telemetry API, and `pyjwt` OAuth gate

Phase: Milestone 2 — Intake, External Bridge, Web Console & Ops
Status: done 2026-12-12 — PR #15 merged (`3283459`), Issue #14 closed
Size: M (3 chunks)
Depends on: 2a
Workflow & Plan: `execute-plan` on `docs/plans/done/03-webhook-ops-and-auth.md`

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
- **Adopted** 2026-12-07 08:44 MST by the Envoy; Delegate spawned as a subagent. RUN_DIR `.bureau/runs/20261207-2b-webhook-ops-auth`, branch `bureau/20261207-2b-webhook-ops-auth` from `d4401c2`, issue #14, PR #15.
- **Checkpoint 01 (design):** cold review 01-1 ESCALATE (signals 4, 6), no artifact defect. Operator approved D-4, D-6 to D-10 and folded in: open mode opt-in by name and fail-closed when unset; probe create, upsert and run return a fixed 403 without auth; an outbound card posted inbound is refused; JWKS refetch gets a minimum interval. Re-review 01-2 PROCEED.
- **Checkpoint 02 (build approval):** 02-1 PROCEED. Challenger round 1: 0 blockers, 14 warnings fixed; round 2: 0 blockers, 9 warnings fixed. 7 prompts, gates after 03, 05 and 07.
- **Checkpoint 03 (phase 1):** CI `verify` green on `60622bf` (277 passed); 03-1 PROCEED.
- **Paused** 2026-12-07 11:55 pm MST at weekly usage 80%, at the checkpoint 04 boundary; resumed by a fresh Delegate.
- **Checkpoint 04 (phase 2):** CI moved to the self-hosted CI box (PR #19) at the operator's call. 04-1 ESCALATE: no canonical gate had run after the post-merge local-mode rule. After bureau PR #171 let CI stand as the canonical gate, CI green on `60bfc71` and 04-2 PROCEED.
- **Checkpoint 05 (final):** CI-mode final gate green on `ebba56a` (732 passed); 05-1 PROCEED. Follow-up commit `be7e280` moved plan 03 to `done/`, CI green. Merged 2026-12-12 00:33 MST as `3283459` (merge commit).
- **Deferred follow-ups filed:** #20 to #26. Issues #7, #10, #11 stay open; #9 stays with plan 08; #8 was fixed in this run.
- **Not done:** the run's regression fixtures were not promoted (no standing `.bureau/regression` suite here, and the fixtures use absolute paths). No Envoy second-pass Challenger ran at merge; the Delegate's 05-1 cold review is the merge gate on record.
