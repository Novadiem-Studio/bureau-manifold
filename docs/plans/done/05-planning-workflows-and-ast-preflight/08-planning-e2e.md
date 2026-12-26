# 08 — bureau-manifold: Postgres e2e for both planning workflows, FR-11 both paths, no-live guard

Coder: The Systemsmith (model tier strong)
Execution-profile: role-default
Plan: `../05-planning-workflows-and-ast-preflight.md` §3 (project `AC-8`, project `AC-9`), `docs/spec.md` FR-4, FR-11. Analog to mirror: `tests/api/test_mcp_and_e2e_build_review_cold.py` (scripted provider e2e).
Acceptance: AC-7 (Postgres), AC-8 (Postgres: all-`overrule`, `fork`, `fix`), AC-9, AC-11, AC-12 (verdict rows), AC-13, AC-15 (including the no-`claude`-on-`PATH` suite run) (run-local).
Reviewability: two new test files. No production change expected. A bug found here is fixed in `src/bureau/worker/workflows/planning.py` with a unit test in `tests/worker/test_planning_producer_unit.py` or `test_planning_review_unit.py`; stop if the fix belongs anywhere else.

Load `novadiem-engineering`, `AGENTS.md`, `project-context.md`. Scripted provider only, local bare Git repo, no network. No push.

Prerequisite: prompts 01 to 07 are green. The workflow: `feature` runs triage, Analizer, Architect, preflight, `design_model` gate, `spec_plan` cold review, Spellwright, preflight, `prompts` cold review, `planning_complete`; `execute-plan` is the same without the Analizer.

## Do

1. New `tests/worker/test_planning_e2e.py`: `pytestmark = pytest.mark.postgres`; database only through `store` / `migrated_db_urls` / `pg_admin_dsn` (never read the environment variable yourself). Build a `StepWorker` with a `GitWorktreeManager(repo_url_resolver=...)` on a local bare repo (import `_init_bare_repo_with_seed_code` from `tests.api.test_mcp_and_e2e_build_review_cold`, do not edit that file), `LocalBareRepoDeliveryTransport`, and your own scripted provider for `conductor`, `analizer`, `architect`, `spellwright` and `cold_reviewer` (model the reviewer on the guard file's, which computes its manifest from `spec.cwd`). Invented names only. Cover:
   - AC-9, `execute-plan` started with `control_plane.create_run`: review blocks round 1, adjudicate routes `fix`, the Architect returns changed text. Capture the v1 `sha256` and `content_text` of `spec.md` and `plan.md` before the bounce; afterwards they are unchanged, v2 exists, and `control_plane.diff_artifacts(..., from_version=1, to_version=2)` is non-empty for both. Continue to `planning_complete`: `closed_at` set, `worktree_path` cleared.
   - AC-9, `feature` variant: each latest version increased by one and every earlier row is unchanged.
   - AC-12: each stage's verdict row has `review_mode` `spec_plan` / `prompts`, `artifact_version_id` = the reviewed `spec.md` / `prompts.md` version, and `diff_sha` = the SHA-256 of that version's `content_text`.
   - AC-7: a `feature` run whose triage suggests `execute-plan` parks at `routine`; `shift` sets `runs.workflow='execute-plan'` and the next spawn row is `architect`; a second run deciding `keep` stays `feature` and spawns `analizer`.
   - AC-8, three Postgres scenarios. Each is an `execute-plan` run from `control_plane.create_run`: triage agrees, the Architect returns a conforming pair, the test approves `design_model` with `control_plane.decide_checkpoint`, and the job is stepped again. Each scenario's `spec_plan` reviewer returns `BLOCKED` with blocker findings whose codes match the verdict pattern. Read every assertion back through `Store`: `list_verdicts` (each `FindingRecord` carries `status` and `overrule_reason`), `list_checkpoints` (`Checkpoint.signals` is read from `bureau.checkpoint_signals`), `list_spawns`, `get_run_by_id`. Below, "the adjudicate spawn" is the `conductor` spawn with `phase='spec_plan_review'` (the run's triage `conductor` spawn has `phase='triage'` and is not it).
     - **All `overrule`:** blockers `spec-gap-1` and `plan-drift-2`; adjudicate routes both `overrule` with reasons `already covered elsewhere` and `out of scope for this run`. Assert both findings have `status='overruled'` and exactly those `overrule_reason` values. Assert the run advanced: the next spawn after the adjudicate spawn is `spellwright` with `phase='prompts'`. Assert no `architect` spawn follows the verdict and no `genuine_fork` checkpoint exists.
     - **`fork`:** blockers `spec-gap-1` (signals `[2, 5]`) and `plan-drift-2` (signals `[5, 7]`), both routed `fork`. Assert the run is `status='awaiting_human'`, `phase='awaiting_spec_plan_fork'`, with one open checkpoint of kind `genuine_fork`. Its `sorted(signals)` equals `[2, 5, 7]` (the union of the reply's signals) and its option keys are `revise`, `accept`, `cancel`. Its `artifact_version_id` is the reviewed `spec.md` version. No spawn follows the adjudicate spawn, and both findings are still `raised`.
     - **`fix`:** the AC-9 run above is the scenario. One blocker, `spec-gap-1`, is routed `fix`. Assert the next spawn after the adjudicate spawn is `architect` with `phase='architecture'`, and the prompt your scripted provider recorded for that spawn contains `spec-gap-1` (spawn rows store no prompt). Assert the finding stays `raised`.
   - AC-11: (a) a `run_create` feature run reaches `awaiting_design_model` with zero `grill` checkpoints and zero `run_decisions`. (b) An interview run, driven to an approved `grill` the way `tests/worker/test_intake_guard_and_brief.py::test_approved_interview_brief_and_cold_task_md_carry_the_spec` does, has the ratified spec text in the Analizer prompt and exactly one `grill` row. In the same `spec.md` series as the interview draft (v1, `created_by_spawn_id` null), the Analizer's output is v2 with a non-null `created_by_spawn_id`. The `design_model` checkpoint binds a `spec.md` version with non-null `created_by_spawn_id`, never the interview draft. (c) The worker creates no `grill` in either run.
   - AC-13: every planning spawn row has a non-null `phase` matching the phase it ran in.
2. New `tests/test_no_live_provider.py` (AC-15): `PLANNING_TEST_MODULES` is exactly
   `tests/rules/test_ast_preflight.py`, `tests/rules/test_conductor_schemas.py`, `tests/rules/test_planning_rules.py`, `tests/rules/test_planning_review.py`, `tests/worker/test_conductor_unit.py`, `tests/worker/test_cold_artifact_review.py`, `tests/worker/test_readonly_checkout.py`, `tests/worker/test_planning_producer_unit.py`, `tests/worker/test_planning_review_unit.py`, `tests/worker/test_planning_e2e.py`, `tests/repositories/test_planning_store.py`, `tests/worker/test_spawn_phase_build_review_cold.py`.
   Check that every listed file exists, and by AST that none imports `bureau.providers.claude_cli` and none carries a `live` marker. `tests/providers/test_claude_argv_modes.py` is left out on purpose: it imports the pure argv builder and runs no provider.

AC-15 also requires the full suite to pass with no `claude` binary on `PATH`: no test here may look for or launch it. The Integration gate P3 block below runs that check. It scrubs `PATH` down to the system directories, fails first if `claude` still resolves there, and then runs the suite with the project interpreter (`.venv/bin/python`, the environment `uv sync --locked` builds; `uv` itself is not on the scrubbed `PATH`, so the suite is not started through `uv run`). It runs with the database variable set, so the planning e2e tests execute instead of skipping. If your machine keeps `git` outside `/usr/bin` and `/bin`, the scrubbed run fails on `git`. Stop and report that. Do not widen `PATH` to a directory that holds `claude`.

## Checkpoint (green before Integration gate P3)

Seams under test: `control_plane` run creation and decisions plus `StepWorker.step_once` against real Postgres (artifact versions, verdict rows, findings, signals, spawn phases). Load `docs/conventions/tdd-seams.md` and mutation-verify (for example: pass no `phase` on one producer spawn and see AC-13 go red).

```bash
uv run ruff check .
uv run mypy src ops tests
env -u BUREAU_TEST_ADMIN_DATABASE_URL -u CI uv run pytest -v -rs tests/worker tests/api tests/services tests/repositories tests/test_no_live_provider.py
BUREAU_TEST_ADMIN_DATABASE_URL="${ADMIN_DSN:?set ADMIN_DSN, see AGENTS.md § 5}" uv run pytest -v -rs tests/worker tests/api tests/services tests/repositories tests/test_no_live_provider.py
```

Without the variable: 0 failed, 0 errors, every skip reason is `Postgres 17 test server unavailable` (every test in `test_planning_e2e.py` skips; `test_no_live_provider.py` passes). With it: 0 failed, 0 skipped.

**Integration gate P3** (last prompt of the job). `ADMIN_DSN` is the local admin DSN from `AGENTS.md` § 5.

```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
env -u BUREAU_TEST_ADMIN_DATABASE_URL -u CI uv run pytest -v -rs
BUREAU_TEST_ADMIN_DATABASE_URL="${ADMIN_DSN:?set ADMIN_DSN, see AGENTS.md § 5}" uv run pytest -v -rs
env -u CI BUREAU_TEST_ADMIN_DATABASE_URL="${ADMIN_DSN:?set ADMIN_DSN, see AGENTS.md § 5}" PATH=/usr/bin:/bin /bin/sh -c 'if command -v claude >/dev/null 2>&1; then echo "claude resolves on the scrubbed PATH" >&2; exit 1; fi; exec .venv/bin/python -m pytest -q -rs'
git diff --exit-code 390a945 -- tests/api/test_interviews_mcp.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/api/test_mcp_and_e2e_build_review_cold.py tests/services/test_interviews_service.py tests/services/test_intake_routing_unit.py tests/worker/test_intake_guard_unit.py tests/providers/test_spawn_accounting.py tests/test_layering.py tests/schema/test_schema_catalog.py tests/repositories/test_job_leases.py
test "$(git diff -U0 390a945 -- tests/worker/test_cold_stager.py | command grep -E '^[+-]' | command grep -vE '^(\+\+\+|---) ')" = "+        phase: str | None = None,"
```

Without the variable: 0 failed, every skip reason is `Postgres 17 test server unavailable`. With it, and on the scrubbed-`PATH` run: 0 failed, 0 skipped, 1 deselected (the scrubbed run exits non-zero before pytest if `claude` resolves). Both guard commands succeed, and the FR-11 tests listed in `00-index.md` "Guard tests" are green.

## Commit

Commit this prompt's work on the worktree branch. Do not push and do not open a pull request.
