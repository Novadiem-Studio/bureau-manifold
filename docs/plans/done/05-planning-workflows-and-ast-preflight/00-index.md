# Job 05 — planning workflows and AST preflight · execution prompts

Canonical plan: `../05-planning-workflows-and-ast-preflight.md` (read it first). The prompts refine it: run-local requirements, acceptance criteria and design decisions are embedded in each prompt, so a prompt can be built without the run's spec.

**Label convention.** A bare `AC-n` in this folder is a run-local acceptance criterion (AC-1 to AC-19). A criterion from `docs/spec.md` is always written "project `AC-n`".

## How to run

Execute 01 to 08 in order. Do not start a step until the previous checkpoint is green. All prompts are The Systemsmith, model tier strong, run from the repository root of the run's worktree. Each ends with a commit on the worktree branch. No prompt pushes, opens a pull request or merges; delivery happens after Integration gate P3 and is not a build step.

- **Shipped analogs to mirror:** `src/bureau/rules/interview.py` (pure Markdown rules), `src/bureau/rules/verdict.py` (schema string, strict model, parser), `run_cold_diff_review` in `src/bureau/worker/stager.py` (one spawn through the runner), `StepWorker` in `src/bureau/worker/runner.py` (the phase machine), `tests/api/test_mcp_and_e2e_build_review_cold.py` (scripted-provider e2e).
- **Single sub-app:** this repo (Python 3.12, Postgres 17). Commands: `uv sync --locked`, `uv run ruff check .`, `uv run mypy src ops tests`, `uv run pytest -v`.
- **Coder context:** load `novadiem-engineering`, `AGENTS.md`, `project-context.md`. Where a checkpoint names seams, load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify them.
- **`ADMIN_DSN`:** the commands below use `ADMIN_DSN`, the local Postgres 17 admin DSN shown in `AGENTS.md` § 5. Shell calls do not share variables, so set it in the same shell call as each command. A command refuses to run when it is unset or empty.

## How Postgres tests skip today

`tests/conftest.py` `pg_admin_dsn` connects to `BUREAU_TEST_ADMIN_DATABASE_URL`, or to its built-in `DEFAULT_ADMIN_DSN` when the variable is unset. If the connection fails it calls `pytest.skip` when `CI` is unset and `pytest.fail` when `CI` is set. The `postgres` marker is only a label. A test skips cleanly only if it reaches the database through `store`, `migrated_db_urls` or `pg_admin_dsn`.

Every test run in this folder has two required outcomes:

- **Without the variable** (`env -u BUREAU_TEST_ADMIN_DATABASE_URL -u CI`, run with `-rs`): 0 failed, 0 errors, and every skip reason reads `Postgres 17 test server unavailable`. If a server answers on the built-in default DSN the tests run instead, and must pass.
- **With it set:** 0 failed, 0 errors, 0 skipped. A full-suite run also shows 1 deselected (the `live` test).

Baseline for comparison, full suite at `390a945` with a deliberately unreachable DSN and `CI` unset: 720 passed, 92 skipped, 1 deselected.

## Guard tests

The guard files stay unedited. The one exception is a single added keyword line in `tests/worker/test_cold_stager.py` (prompt 02). Every checkpoint runs the check below.

FR-11 tests that must stay green after every chunk:

- Direct path (`run_create`, no interview, no `grill`):
  - `tests/api/test_interviews_mcp.py::test_run_create_direct_path_enqueues_without_interview_or_grill`
  - `tests/repositories/test_interview_store.py::test_interview_run_enqueues_nothing_while_direct_run_enqueues_one`
  - `tests/worker/test_intake_guard_and_brief.py::test_run_create_brief_and_task_md_are_unchanged`
  - `tests/api/test_mcp_and_e2e_build_review_cold.py::test_interview_is_documented_as_optional_with_run_create_the_direct_path`
  - `tests/services/test_interviews_service.py::test_cancel_on_a_run_create_run_takes_the_worker_path`
  - `tests/services/test_intake_routing_unit.py::test_finish_interview_on_a_run_create_run_is_wrong_phase_before_any_other_read`
- Interview path (`grill` ratifies interview runs only):
  - `tests/api/test_interviews_mcp.py::test_interview_finish_enqueues_zero_jobs_until_grill_approve`
  - `tests/services/test_interviews_service.py::test_grill_approve_enqueues_one_job_and_replay_is_idempotent`
  - `tests/services/test_interviews_service.py::test_grill_revise_reopens_interview_and_second_finish_writes_v2`
  - `tests/repositories/test_interview_store.py::test_grill_approve_queues_run_with_one_job_and_replay_is_idempotent`
  - `tests/repositories/test_interview_store.py::test_non_grill_checkpoint_without_new_kwargs_behaves_as_before`
  - `tests/worker/test_intake_guard_and_brief.py::test_worker_parks_intake_job_without_requeue_loop`
  - `tests/worker/test_intake_guard_and_brief.py::test_approved_interview_brief_and_cold_task_md_carry_the_spec`
  - `tests/worker/test_intake_guard_unit.py::test_intake_job_is_parked_without_requeue_or_drain`
  - `tests/worker/test_intake_guard_unit.py::test_task_inputs_use_the_latest_approved_grill_spec`
  - `tests/worker/test_intake_guard_unit.py::test_task_inputs_ignore_a_grill_not_stored_as_the_exact_key`
  - `tests/services/test_intake_routing_unit.py::test_grill_decision_reaches_the_store_normalised_with_its_transition`
  - `tests/services/test_intake_routing_unit.py::test_non_grill_checkpoint_takes_todays_path`

Other guard files: `tests/api/test_mcp_and_e2e_build_review_cold.py` (whole file), `tests/worker/test_cold_stager.py`, `tests/providers/test_spawn_accounting.py`, `tests/test_layering.py`, `tests/schema/test_schema_catalog.py`, `tests/repositories/test_job_leases.py`.

### Guard-file check, P1 form (prompt 01 and Integration gate P1)

```bash
git diff --exit-code 390a945 -- tests/api/test_interviews_mcp.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/api/test_mcp_and_e2e_build_review_cold.py tests/services/test_interviews_service.py tests/services/test_intake_routing_unit.py tests/worker/test_intake_guard_unit.py tests/providers/test_spawn_accounting.py tests/test_layering.py tests/schema/test_schema_catalog.py tests/repositories/test_job_leases.py tests/worker/test_cold_stager.py
```

### Guard-file check, P2 and P3 form (prompts 02 to 08, gates P2 and P3)

```bash
git diff --exit-code 390a945 -- tests/api/test_interviews_mcp.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/api/test_mcp_and_e2e_build_review_cold.py tests/services/test_interviews_service.py tests/services/test_intake_routing_unit.py tests/worker/test_intake_guard_unit.py tests/providers/test_spawn_accounting.py tests/test_layering.py tests/schema/test_schema_catalog.py tests/repositories/test_job_leases.py
test "$(git diff -U0 390a945 -- tests/worker/test_cold_stager.py | command grep -E '^[+-]' | command grep -vE '^(\+\+\+|---) ')" = "+        phase: str | None = None,"
```

Either command failing fails the check.

## Steps

### Phase P1: AST preflight
- **01** — The Systemsmith · rules: `markdown-it-py` pin and `ast_preflight.py` (AC-1, AC-2, AC-3). Integration gate P1 follows.

### Phase P2: store surface and Conductor
- **02** — The Systemsmith · repositories, migration 0005: spawn phase key, scope paths, finding overrule (AC-13; store part of AC-7, AC-8)
- **03** — The Systemsmith · rules + worker: Conductor schemas and adapter (AC-5, AC-6; parser part of AC-18). Integration gate P2 follows.

### Phase P3: planning workflows
- **04** — The Systemsmith · stager: clean-room review of planning artifacts (AC-12)
- **05** — The Systemsmith · git, argv, rules: producer plumbing (AC-16, AC-19; `fork_options` part of AC-17)
- **06** — The Systemsmith · worker: planning driver, producer half; planning-version rule for the shared `spec.md` series (AC-4, AC-7, AC-10, AC-11, AC-17, AC-18)
- **07** — The Systemsmith · worker: planning driver, review half; rewrites 06's one approve test (AC-4, AC-8, AC-10, AC-11, AC-14, AC-17, AC-18)
- **08** — The Systemsmith · tests: Postgres e2e, FR-11 both paths, no-live guard, no-`claude` suite run (AC-7, AC-8, AC-9, AC-11, AC-12, AC-13, AC-15). Integration gate P3 follows.

## Integration gates

All three gates run the same commands, then both test outcomes, then the guard-file check (P1 form for P1, P2 and P3 form for the others):

```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
env -u BUREAU_TEST_ADMIN_DATABASE_URL -u CI uv run pytest -v -rs
BUREAU_TEST_ADMIN_DATABASE_URL="${ADMIN_DSN:?set ADMIN_DSN, see AGENTS.md § 5}" uv run pytest -v -rs
```

A gate does not pass on the without-variable run alone.

Integration gate P3 adds one more run (AC-15): the full suite against Postgres with `PATH` scrubbed to the system directories. It fails before pytest if `claude` still resolves, and it calls the project interpreter directly because `uv` is not on the scrubbed `PATH`. Prompt 08 explains it.

```bash
env -u CI BUREAU_TEST_ADMIN_DATABASE_URL="${ADMIN_DSN:?set ADMIN_DSN, see AGENTS.md § 5}" PATH=/usr/bin:/bin /bin/sh -c 'if command -v claude >/dev/null 2>&1; then echo "claude resolves on the scrubbed PATH" >&2; exit 1; fi; exec .venv/bin/python -m pytest -q -rs'
```

## Non-negotiable gotchas

- **Cleanroom (public repo).** No session link, personal machine path, email, internal hostname, IP address or credential in any tracked file. Fixtures use invented names (`acme-org/atlas-service`) and `tmp_path`.
- **No live spend.** Every Conductor, producer and reviewer spawn in tests goes through `GuaranteedSpawnRunner` wrapping a stub `RuntimeProvider`. Never run the real `claude` CLI, a paid API or an external service.
- **Layering.** `src/bureau/rules/` is pure. SQL lives only in `src/bureau/repositories/`. `bureau.worker.stager` must not reach `bureau.providers.external_context` or `mcp`.
- **The planning worker never opens a `grill` checkpoint.** The interview is the grill (`FR-11`).
- **Checkpoint kinds are fixed.** Stage forks are `genuine_fork`, the triage mismatch is `routine`, the human design gate is `design_model`. The open-gate rule reads the latest checkpoint of the phase's kind, so a wrong kind parks on the wrong gate.
- **`spec.md` is one series with the interview's.** Planning versions are the rows with `created_by_spawn_id` not null (prompt 06); an interview draft is never preflighted, reviewed or bound by the planning driver.
- **Migrations are forward-only.** Add `0005_spawn_phase.sql`; never edit 0001 to 0004. No new table, function, trigger, view or `DO` block.
- **The diff review path stays byte-identical.** `build_cold_review_prompt` is not edited.
- **No new endpoint or MCP tool.** `converse` is built and left unwired.

## Coupling seams

One coder, so no cross-coder seam. In-run contracts (producer to consumer):

| Contract | Built | Consumed | Smoke |
|---|---|---|---|
| `check_spec_plan`, `check_prompts`, `format_report`, `contract_text` | 01 | 05, 06, 07 | `uv run pytest tests/rules/test_ast_preflight.py` |
| `SpawnSpec.phase`, scope-path methods, `overrule_findings` | 02 | 03, 06, 07 | `BUREAU_TEST_ADMIN_DATABASE_URL="${ADMIN_DSN:?set ADMIN_DSN, see AGENTS.md § 5}" uv run pytest tests/repositories/test_planning_store.py` |
| `Conductor`, reply models | 03 | 06, 07 | `uv run pytest tests/worker/test_conductor_unit.py` |
| `run_cold_artifact_review` | 04 | 07 | `uv run pytest tests/worker/test_cold_artifact_review.py` |
| `create_readonly_checkout`, `src/bureau/rules/planning.py` | 05 | 06, 07 | `uv run pytest tests/rules/test_planning_rules.py tests/worker/test_readonly_checkout.py` |
| `PlanningDriver` | 06, 07 | 08 | `uv run pytest tests/worker` |
