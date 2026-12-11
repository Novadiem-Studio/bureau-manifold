# Job 03 — webhook-ops-and-auth · execution prompts

Repo plan doc: [`../03-webhook-ops-and-auth.md`](../03-webhook-ops-and-auth.md) (background only). The run's
approved design spec is not in this repo; each prompt writes out every contract, shape and acceptance case you
need, so work from the prompt. `R-n` / `AC-n` / `D-n` in the prompts are that spec's labels (requirements R-1..R-13,
acceptance criteria AC-1..AC-16, decisions D-1..D-14); the project's own criteria are always written "project AC-6" /
"project AC-7".

**Precedence.** Where the repo plan doc differs from a prompt's Do steps, the Do steps win: they follow the run
spec's "Drift findings" (plan vs code at `d4401c2`). The differences: the migrations are `0003` and `0004`, not
`0002` (which is taken by `0002_interview_turn_command.sql`); there is no `health_probe_results` table, the latest
probe result lives in columns on `bureau.health_probes` (D-4); open mode is named by `BUREAU_AUTH_MODE=open`, not
inferred from missing variables (D-14a), and there are seven new env vars, not two.

## How to run

- Execute in order 01 to 07. Do not start a step until the previous step's checkpoint is green. Phase
  boundaries (after 03, 05, 07) are integration gates: the Conductor pushes and waits for CI on Postgres 17.
- Every prompt: `Coder: The Systemsmith`, model tier **strong (opus)**, the Systemsmith role default.
- Single sub-app: this repo (`bureau-manifold`, Python 3.x, FastAPI, psycopg, Postgres 17). Read `AGENTS.md`
  and `docs/spec.md` before changing anything, and load the `novadiem-engineering` skill.
- Shipped features to mirror: `providers/external_context.py` (Protocol + Null + `from_env`, injected through
  `create_app` and `build_mcp_surface`), `POST /v1/projects` upsert (`app.py:168-183`), `McpGate`
  (`api/mcp_server/gate.py`, pure ASGI with fixed refusal bodies), `_enqueue_job_tx` (`postgres.py:305-315`).
- **No local Postgres.** DB-backed tests (`pytestmark = pytest.mark.postgres`) run only in PR CI on Postgres 17;
  locally they skip. Local checkpoint for every prompt:
  `uv run ruff check .`, `uv run mypy src ops tests` (strict), and the DB-free pytest subset
  (`uv run pytest -v`; `postgres`-marked tests skip). Write the DB tests anyway; CI proves them.
- **DB-only seams cannot be mutation-checked locally.** Where a prompt's seam is a Postgres-backed test, the
  mutation check can only run in CI; say so in the handoff instead of claiming it. To get that proof early, the
  Conductor pushes the PR head after prompt 01 and again after prompt 02, so CI runs the DB tests (AC-1 and AC-13
  first) before later prompts build on them. You never push.
- **Seam discipline (applies to every checkpoint).** Test through a public seam (endpoint, service method, store
  call, job side effect), not private helpers; no assertion that only repeats the implementation's own condition.
  Mutation-verify each declared seam: break or invert the guarded behavior in a throwaway edit, confirm the test
  fails, restore, rerun green. If a mutation cannot be applied safely, say why and treat the seam as unverified.
- **Staging.** Stage by explicit path (`git add <file> ...`), never `git add -A` or `git add .`, and never stage
  `docs/plans/todo/03-webhook-ops-and-auth/` (the Conductor commits this prompt folder).
- Commit on the run branch, one commit per prompt. Every commit message ends with
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Do not push; the Conductor pushes at gates.

## Steps

### Phase 1: Idempotent chat webhook bridge (project AC-6)
- **01** — The Systemsmith · bureau-manifold: migration 0003, in-transaction delivery claim in the store (C1a)
- **02** — The Systemsmith · bureau-manifold: signing rules, webhook service, signed inbound route, `delivery_key` through the shared services (C1b)
- **03** — The Systemsmith · bureau-manifold: outbound checkpoint cards, notifier, `_open_checkpoint` helper, httpx2 to runtime (C1c)

Integration gate 1 after 03: CI green incl. AC-1..AC-6 and AC-13 (delivery half).

### Phase 2: Health probes and host telemetry (backend half of project AC-7)
- **04** — The Systemsmith · bureau-manifold: migration 0004, probe/telemetry models, pure rules, store methods (C2a)
- **05** — The Systemsmith · bureau-manifold: probe client, host reader, ops service, ops REST routes, open-mode 403 guard, `AuthConfig` dataclass (C2b)

Integration gate 2 after 05: CI green incl. AC-7, AC-8, AC-13, AC-15(a).

### Phase 3: Opt-in JWT gate and sanitized validation errors (backend half of project AC-7)
- **06** — The Systemsmith · bureau-manifold: `api/auth.py` (env, JWKS throttle, verifier, bearer middleware), tokens added to C2b tests (C3a)
- **07** — The Systemsmith · bureau-manifold: sanitized 422 handler (issue #8), config docs (C3b)

Integration gate 3 after 07 (final): CI green for the whole suite (AC-14).

## Non-negotiable gotchas

- **Optional-interview rule (settled operator rule).** The spec intake interview is optional. `run_create`
  (MCP tool and `POST /v1/runs`) keeps enqueuing its worker job at once with no interview and no `grill`
  gate (`services/control_plane.py:81-110`). Webhook `checkpoint_decide` / `run_message` go through the same
  shared service functions as REST and MCP. These 16 guard tests are the canonical list (the same 16 as the run plan) and must pass after every prompt, and none may
  be edited except the single D-3 line in prompt 02:
  1. `tests/api/test_interviews_mcp.py::test_run_create_direct_path_enqueues_without_interview_or_grill`
  2. `tests/api/test_interviews_mcp.py::test_interview_finish_enqueues_zero_jobs_until_grill_approve`
  3. `tests/api/test_mcp_and_e2e_build_review_cold.py::test_interview_is_documented_as_optional_with_run_create_the_direct_path`
  4. `tests/repositories/test_interview_store.py::test_interview_run_enqueues_nothing_while_direct_run_enqueues_one`
  5. `tests/repositories/test_interview_store.py::test_grill_approve_queues_run_with_one_job_and_replay_is_idempotent`
  6. `tests/repositories/test_interview_store.py::test_non_grill_checkpoint_without_new_kwargs_behaves_as_before`
  7. `tests/repositories/test_interview_store.py::test_decide_checkpoint_locks_run_before_checkpoint`
  8. `tests/repositories/test_interview_store.py::test_concurrent_approve_and_cancel_never_deadlock`
  9. `tests/services/test_interviews_service.py::test_grill_approve_enqueues_one_job_and_replay_is_idempotent`
  10. `tests/services/test_interviews_service.py::test_steering_tools_on_an_intake_run_enqueue_nothing`
  11. `tests/services/test_intake_routing_unit.py::test_grill_decision_reaches_the_store_normalised_with_its_transition`
  12. `tests/services/test_intake_routing_unit.py::test_run_message_enqueues_only_outside_intake`
  13. `tests/services/test_intake_routing_unit.py::test_non_grill_checkpoint_takes_todays_path` (D-3: its exact-kwargs dict gains `"delivery_key": None`, one line, prompt 02)
  14. `tests/worker/test_intake_guard_and_brief.py::test_run_create_brief_and_task_md_are_unchanged`
  15. `tests/worker/test_intake_guard_unit.py::test_intake_job_is_parked_without_requeue_or_drain`
  16. `tests/repositories/test_job_leases.py::test_concurrent_workers_never_double_lease_a_run`
  (DB-backed ones prove in CI; the DB-free ones must be green locally at every checkpoint.)
- **Drain recipe (replay tests).** `complete_job` requeues by default: `requeue_unprocessed=True` re-enqueues
  while any command is unprocessed (`postgres.py:806-832`). So the recipe is `claim_next_job(worker_id=...)`;
  `mark_commands_processed` for every id `list_commands(run_id, unprocessed_only=True)` returns;
  `complete_job(job_id, worker_id=..., requeue_unprocessed=False)`; then assert `worker_jobs` has no `pending`
  or `leased` row for the run. `claim_next_job` is not per run, so assert the claimed job's `run_id` is the
  run's. The partial unique index `worker_jobs_active_run_idx` (`0001_initial.sql:179-181`) only blocks a
  second job while the first is active, so a concurrent-only test can pass without the dedup; the sequential
  replay after a drain is the red test for a duplicate enqueue.
- **Migrations are forward-only plain SQL.** `0003` (prompt 01) and `0004` (prompt 04); never edit an applied
  one, no SQL functions/triggers/views/`DO` blocks, no new `json`/`jsonb`, bigint identity PKs. 0003 must NOT
  re-issue 0001's schema-wide `grant select, insert, update, delete on all tables`
  (`0001_initial.sql:380-381`); grant only `select, insert` on `bureau.webhook_deliveries` and `usage` on
  `bureau.webhook_deliveries_id_seq`. **That sequence name appears in 0003 (prompt 01), in the grants
  assertion of `tests/schema/test_schema_catalog.py` (AC-13, prompt 01) and in the spec; keep the spelling
  identical everywhere.**
- **Layering (`tests/test_layering.py`).** `rules/` is pure (stdlib `hmac`/`hashlib`/`re` only; `urllib.parse`
  is forbidden there); SQL and psycopg only in `repositories/`; `services/` and `api/` use the `Store` protocol.
- **Fixed, sanitized errors.** Every 401 (signature or JWT) is body bytes exactly `{"error":"unauthorized"}`
  with header `www-authenticate: Bearer`, with no issuer, audience, secret, key id or JWKS URL anywhere.
  Validation failures never echo submitted values or caller key names.
- **Open-mode guard order (R-12).** `POST /v1/ops/probes` and `POST /v1/ops/probes/run` refuse with 403
  `{"error":"probes_disabled"}` when no `AuthConfig` reached `create_app`, before body schema validation,
  store access or any fetch. FastAPI decodes a JSON body before it solves dependencies, so non-JSON gets 422
  instead. If FastAPI ordering disagrees with the test, parse the body manually after the guard (prompt 05).
- **Public-repo cleanroom (`AGENTS.md` section 1).** Invented fixtures only: `acme-org/atlas-service`,
  `*.thebureau.invalid` / `*.atlas-service.invalid` hosts, made-up secrets and keys. No real hosts, secrets,
  IPs or emails anywhere (code, tests, migrations, docs, commit messages).
- **Never modify** `docs/build-plan/HANDOFF.md`, `docs/build-plan/SUPERVISOR-STATE.md` or
  `docs/build-plan/runs/2b-webhook-ops-auth.md`. Do not touch `web/`, `src/bureau/worker/stager.py`,
  `rules/verdict.py` or `providers/base.py`. Do not edit `uv.lock` by hand (prompt 03 regenerates it with `uv lock`).
- Env-name constants containing `SECRET` carry `# noqa: S105 - an env var name, not a secret`
  (precedent `providers/external_context.py:44`).
- `app.py` is kept without `from __future__ import annotations` (`AGENTS.md` section 2); keep it that way.

## Coupling seams

Single coder (The Systemsmith), so no cross-coder Coupler. Cross-prompt contracts, named in both halves:
- 01 to 02: `delivery_key: str | None = None` on `Store.append_command` / `Store.decide_checkpoint`;
  `DuplicateDeliveryError` for a claimed key.
- 02 to 03: `rules/webhooks.sign_body(secret, direction, body)` and the inbound route; 03 adds
  `checkpoint_card` and the notifier, and posts captured card bytes at 02's route.
- 04 to 05: store methods `upsert_health_probe`, `list_health_probes`, `delete_health_probe`,
  `record_probe_result`, `get_ops_snapshot`, models `HealthProbe` / `OpsSnapshot`, rules in `rules/probes.py`.
- 05 to 06: `api/auth.py` `AuthConfig` dataclass and `create_app(auth=...)`; 06 extends both and installs
  the middleware, and adds bearer tokens to 05's test files in the same commit.
