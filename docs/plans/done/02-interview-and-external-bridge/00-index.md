# Job 02 — Interview and external bridge · execution prompts

Canonical plan: [`../02-interview-and-external-bridge.md`](../02-interview-and-external-bridge.md). Read it first. The run's `spec.md` / `plan.md` decisions (D-n), requirements (R-n) and acceptance criteria (AC-n) are carried inline in each prompt, so a coder never needs the run directory.

## How to run

Execute in order 01 -> 05. Do not start a step until the previous step's checkpoint is green. Each step is one commit set on the run branch.

- **Analog to mirror (shipped, Milestone 1):** `run_create` end to end: `RunCreateArgs` / `ToolDefinition` in `src/bureau/api/mcp_server/tools.py`, `_dispatch_sync` in `server.py`, `post_run` in `src/bureau/api/app.py`, `control_plane.create_run`, `PostgresStore.create_run`. Adapt, do not rewrite.
- **Ship order:** single sub-app (the repo root, Python 3.12). 01 contract, 02 bridge, 03 service + worker, 04 surfaces + docs, 05 seams. Integration gates: after 04 (Phase 1) and after 05 (Phase 2).
- **Local verification (every step):**

```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
BUREAU_TEST_ADMIN_DATABASE_URL=<local Postgres 17 admin URL> uv run pytest -v
```

  Run the pytest line when a local Postgres 17 is available; CI on the PR is authoritative. Every step must leave these existing tests green: `tests/api/test_mcp_and_e2e_build_review_cold.py`, `tests/worker/test_cold_stager.py`, `tests/schema/test_schema_catalog.py`, `tests/test_layering.py`.
- Load the Bureau tdd-seams convention (path supplied by the Conductor at dispatch) for every checkpoint that names a seam, and mutation-verify those seam tests before handoff.
- Commit messages end with the trailer line `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Operator clarification S-1 (binding): the interview is OPTIONAL

The spec intake interview is optional. A run can still be handed a job directly.

- `run_create` (MCP tool and `POST /v1/runs`, shipped in Milestone 1) keeps creating the run in `queued/queued` and enqueuing its worker job at once, with no interview and no `grill` checkpoint. No change in this job may alter that.
- The mandatory written `spec.md` v1 and `grill` ratification gate applies **only** to runs that START as an interview (`interview_start` ... `interview_finish`).
- Two regression tests are required and live side by side in `tests/api/test_interviews_mcp.py` (prompt 04): `test_interview_finish_enqueues_zero_jobs_until_grill_approve` and `test_run_create_direct_path_enqueues_without_interview_or_grill`. The store-level half (`create_run` still leaves exactly one pending job) lands in prompt 01; the brief and `task.md` byte-identity half for `run_create` runs lands in prompt 03.
- Documentation owners: `docs/spec.md` FR-11, the `guide_get` "interviews" topic, `INSTRUCTIONS`, and `AGENTS.md` §4 must say plainly that the interview is optional and `run_create` is the direct path (prompt 04). Today FR-11 (headed "Spec Intake Interview & Mandatory Written Ratification") and AGENTS.md line 25 (bold label "Mandatory written spec ratification") read as "mandatory on every run"; they are rewritten, not appended to (run spec D-17). Prompt 04's AC-13 test pins the rewrite: both texts contain "optional" and `run_create`, and neither "Mandatory" label survives.

## Steps

### Phase 1: Optional interview intake + warm bridge

- **01** — The Systemsmith · repo root: interview contract (migration 0002, models, exceptions, pure rules, store methods)
- **02** — The Systemsmith · repo root: warm-only `ExternalContextBridge` and its structural isolation tests
- **03** — The Systemsmith · repo root: interview service, grill routing, intake guards in steering tools, worker park guard and brief composition
- **04** — The Systemsmith · repo root: MCP tools, REST routes, guide, docs, bridge injection (Phase 1 integration-gate point)

### Phase 2: Execution sandbox and credential seams

- **05** — The Systemsmith · repo root: `ExecutionSandbox` and `CredentialProvider` seams (Phase 2 integration-gate point)

All five prompts are The Systemsmith, `Execution-profile: role-default`, strong (opus) tier: each touches durable state, a transaction guard, the worker state machine or the credential path, where a wrong result does not announce itself.

## Non-negotiable gotchas

Public-repo cleanroom (AGENTS.md §1):
- No personal home-directory paths, real hostnames, IPs, emails or session links in tracked files, commit messages or PR text. Invented fixtures only: `acme-org/atlas-service`, `mcp.thebureau.invalid`, `*.invalid` hosts.
- No paid API calls, no real external hosts, no deploys, no provisioning. The bridge is tested only against in-process stub servers (an `mcp` low-level `Server`; for the URL-target bearer-header and client-close paths, success and failure, an `httpx2.MockTransport` behind a monkeypatched `create_mcp_http_client`; tests may import `httpx2`, `src` may not).

Stack:
- No ORMs, no Alembic, no FastMCP. psycopg and SQL live only in `src/bureau/repositories/` (`tests/test_layering.py` enforces it). Business rules live in `rules/` and `services/`; the store only compares and persists.
- Migrations are forward-only plain SQL. Never edit `migrations/0001_initial.sql`. The only schema change is `migrations/0002_interview_turn_command.sql`. Zero SQL functions, triggers, procedures, views or `DO` blocks. bigint identity PKs. No searchable json/jsonb.
- MCP is bare-root (`POST /`, never `/mcp`); `guide_get` stays `TOOLS[0]`; `INSTRUCTIONS` <= 2000 chars; tool names object-first (`interview_start`, never `start_interview` on the wire); error envelopes are fixed strings that never echo input.
- `src/bureau/api/app.py` has no `from __future__ import annotations` (FastAPI body models must resolve). All three REST interview handlers are sync `def`, never `async def` (the bridge's `anyio.run` needs a thread with no running event loop).
- mypy runs strict over `src ops tests`. No untyped escapes without a comment saying why.

Concurrency and state (the silent-bug surfaces in this job):
- **Lock order is run row, then checkpoint row, on every write path** (D-9). `decide_checkpoint` reads the checkpoint's `run_id` unlocked, locks the run `for no key update`, then locks the checkpoint `for update`. A future write that locks a checkpoint first reintroduces a deadlock cycle.
- `complete_job(..., requeue_unprocessed=False)` is the only way the worker parks an intake job; plain `complete_job` re-enqueues forever because an intake run always holds its unprocessed `dispatch` command (D-13).
- Stored grill decision text is always the normalised lower-case key (`approve` / `revise`), never the caller's raw string (D-9); the worker's exact-match lookup depends on it (D-14).
- External context text is returned to the caller and written nowhere (D-15); `src/bureau/worker/stager.py` must never import or receive the bridge.

## Coupling seams

Single coder, so no Coupler. These contracts are shared between prompts and are named in both halves:

- **Store contract** (built in 01, consumed by 03): `create_interview_run`, `upsert_run_decisions`, `list_run_decisions`, `get_checkpoint`, `open_ratification_checkpoint`, extended `decide_checkpoint`, `complete_job(requeue_unprocessed)`, `cancel_intake_run`; rules in `rules/interview.py`. Smoke: `uv run pytest tests/repositories/test_interview_store.py tests/rules/test_interview_rules.py -v`.
- **Bridge contract** (built in 02, consumed by 03 and 04): `ExternalContextBridge`, `NullExternalContextBridge`, `McpExternalContextBridge`. Smoke: `uv run pytest tests/providers/test_external_context.py -v`.
- **Service contract** (built in 03, consumed by 04): `services/interviews.py` functions and result dataclasses, `RunDetail.decisions`. Smoke: `uv run pytest tests/services tests/worker/test_intake_guard_and_brief.py -v`.
- **Error codes** (01 defines, 04 maps to fixed MCP strings and REST statuses): `wrong_phase` (REST 409), `spec_incomplete` (REST 400).
