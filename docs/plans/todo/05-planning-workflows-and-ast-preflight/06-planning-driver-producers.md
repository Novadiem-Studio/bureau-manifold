# 06 — bureau-manifold: planning driver, producer half

Coder: The Systemsmith (model tier strong)
Execution-profile: role-default
Plan: `../05-planning-workflows-and-ast-preflight.md` §2 (workflows chunk), `docs/spec.md` FR-3, FR-4, FR-11, project `AC-8`, project `AC-9`. Analogs to mirror: `StepWorker._drive_build_review_cold`, `_handle_adjudication_decision` and `_handle_merge_decision` in `src/bureau/worker/runner.py`.
Acceptance: AC-4 (spec_plan stage, preflight part), AC-7, AC-10, AC-11 (no worker `grill`), AC-17 (pre-review rows: F-C3, F-C4, F-C5), AC-18 (producer and triage, plus a non-`complete` producer spawn still failing the run) (run-local).
Reviewability: new `src/bureau/worker/workflows/__init__.py` and `planning.py`, narrow edits to `src/bureau/worker/runner.py`, one new test (`tests/worker/test_planning_producer_unit.py`). No review stage (prompt 07), no SQL, no delivery call, no new store method, no change to `src/bureau/rules/`. Stop if one seems needed.

Load `novadiem-engineering`, `AGENTS.md`, `project-context.md`. Scripted stub provider only. No push.

Prerequisites: `check_spec_plan`, `format_report` (01); scope-path methods, `SpawnSpec.phase` (02); `Conductor.triage` returning `workflow` and `scope_globs` (03); `create_readonly_checkout`, `src/bureau/rules/planning.py` (05).

## Do

1. New package `src/bureau/worker/workflows/` with `planning.py`: `PlanningDriver(store, spawn_runner, git_manager, stage_root, conductor, open_checkpoint, task_inputs)` and `drive(run, project, heartbeat)`. `open_checkpoint` and `task_inputs` are `StepWorker`'s bound `_open_checkpoint` and `_task_inputs`, borrowed, not copied. Do not import `bureau.worker.runner` at runtime (the runner imports this module); type the heartbeat as a small `Protocol` with `assert_active()`, and call it before every spawn.
2. Phases (names from `bureau.rules.planning`):

   | Phase | Work | Next |
   |---|---|---|
   | `queued` | read-only checkout; store `worktree_path` and `base_sha` | `triage` |
   | `triage` | `Conductor.triage` on the brief; `replace_run_scope_paths` | `analysis` (feature) or `architecture` (execute-plan); on a workflow mismatch open a `routine` checkpoint (`keep`, `shift`) at `awaiting_triage_decision` |
   | `awaiting_triage_decision` | `keep`, or `shift` (set `runs.workflow` to the other planning workflow) | that workflow's first producer phase |
   | `awaiting_triage_fork` | `genuine_fork`, F-C5 | `revise` to `triage`; `cancel` |
   | `analysis` | Analizer spawn, save `spec.md` | `architecture`, or `awaiting_analysis_fork` |
   | `awaiting_analysis_fork` | `genuine_fork`, F-C3 | `revise` to `analysis`; `cancel` |
   | `architecture` | Architect spawn, save `spec.md` and `plan.md`, `check_spec_plan`; on failure rework with `format_report` | pass: `awaiting_design_model` (or `spec_plan_review` if design is already approved); exhausted: `awaiting_spec_plan_fork` |
   | `awaiting_design_model` | `design_model`: `approve`, `revise`, `cancel` | `spec_plan_review`; `architecture`; cancelled |
   | `awaiting_spec_plan_fork` | `genuine_fork`; F-C3 and F-C4 only in this prompt: `revise`, `cancel` | `architecture`; cancelled |

3. Rules:
   - The brief is `compose_task_brief(*task_inputs(run.id))` or `run.title`. That gives the ratified spec for interview runs and the dispatch and message notes (both kinds, on every run) for `run_create` runs. Correction text for a `revise` is never read from the decision: `control_plane.decide_checkpoint` stores only the option key. Operator text reaches the brief only as a `message` command sent with `control_plane.send_run_message` before the decision, which `task_inputs` then returns among the notes. The driver re-reads `task_inputs` for every producer spawn, so each rework sees every note committed so far.
   - Producers: `resolve_role_model` for `analizer` / `architect`, `cwd` the checkout, `isolated=False`, `read_only=True`, `json_schema` the reply schema, `phase=run.phase`. A non-`complete` status raises `BureauError` and the run fails as on the coder path (only a `complete` spawn with a reply that fails its schema is rework).
   - Every parsed reply is saved as a new version with `save_artifact` (`spec`/`spec.md`, `plan`/`plan.md`) and `created_by_spawn_id` = the producer spawn's record id (the returned `completed.record.id`, as the coder path's `diff.patch` save in `src/bureau/worker/runner.py` does), even when the text is unchanged and even when preflight then fails.
   - **Planning versions.** `spec.md` is one series shared with the interview: `interviews.finish_interview` (`src/bureau/services/interviews.py`, `SPEC_ARTIFACT_NAME`) already saves `spec`/`spec.md` versions with `created_by_spawn_id` null, and planning output continues that series (v2 on for an interview run). A **planning version** is an `artifact_versions` row with `created_by_spawn_id` not null. Everywhere this driver and prompt 07 say "latest `spec.md`" / "latest primary version" (builder `spec_md` / `plan_md` arguments, preflight input, `design_model` binding, fork binding, verdict reviews latest), it means the latest planning version of that name, read from `list_artifacts`. An interview draft is never passed to a builder as `spec_md`, never preflighted and never bound to a checkpoint; it reaches producers only through the brief. Before any planning `spec.md` exists, builder artifact arguments are `None` and a fork binds `artifact_version_id=None`.
   - A reply raising `ProducerOutputError` saves nothing, counts as a spawn in the window, and the next spawn gets the parse error as a rework note.
   - **Bounce window**, from stored state only: it starts at `resolved_at` of the run's most recently resolved checkpoint of any kind, else `run.created_at`. Count this role's `list_spawns` rows started after it. When a rework would be the fourth spawn (`bounce_window_exhausted`), open the stage fork instead. The cause is that of the round that needed the fourth spawn (malformed reply F-C3, preflight F-C4). Pass `bounce_no` = that role's spawns already in the window.
   - A later `revise` after F-C4 rebuilds the preflight report by running `check_spec_plan` on the latest planning versions.
   - **Design is approved** only if the run's most recent `design_model` checkpoint is resolved with `approve`. So a `revise` before approval leads back to `awaiting_design_model`.
   - `design_model` binds the latest planning `spec.md` version. Every fork is opened with `open_checkpoint(kind="genuine_fork", ...)` (never `routine`), binds the latest planning `spec.md` version if one exists, carries signal 7, and takes options from `fork_options`. The triage mismatch is the only `routine` checkpoint.
   - `triage` retries in the same job up to `CONDUCTOR_ATTEMPTS` on `ConductorOutputError` only, then opens F-C5.
   - **Open gate:** every `awaiting_*` phase first reads the latest checkpoint of its kind; if it is still `open`, set `status='awaiting_human'` and return without spawning. Phase to kind: `awaiting_triage_decision` reads `routine`; `awaiting_design_model` reads `design_model`; `awaiting_triage_fork`, `awaiting_analysis_fork`, `awaiting_spec_plan_fork` (and 07's `awaiting_prompts_fork`) read `genuine_fork`. A fork opened as `routine` would be read by the triage gate, so the kind is part of the contract.
   - `cancel` removes the checkout and closes the run as `_handle_adjudication_decision` does.
   - A phase this driver does not own raises `InvalidRequestError`; comment it with `shortcut:`.
   - Never create a `grill` checkpoint. No delivery transport call. `full_tilt` has no effect.
4. **Interim:** entering `spec_plan_review` raises `InvalidRequestError("spec_plan_review lands in prompt 07")`. Prompt 07 replaces it and rewrites `test_design_model_approve_leaves_the_gate` (step 6), the only test here that reaches it.
5. `src/bureau/worker/runner.py`: in `StepWorker.__init__` build `Conductor` and `PlanningDriver` from the existing spawn runner (no store call during construction). In `step_once`, dispatch `feature` and `execute-plan` to `drive`; keep today's refusal for `bureau-lite`, `bug-fix`, `code-review`. Leave `_drive_build_review_cold` alone.
6. New `tests/worker/test_planning_producer_unit.py`: stub store (`cast(Store, ...)`) and a scripted provider keyed on `spec.role` and `spec.phase`. No database. Exactly one test function decides `approve` on `design_model`: name it `test_design_model_approve_leaves_the_gate`. In this prompt it asserts the run leaves `awaiting_design_model` and the driver raises the interim `InvalidRequestError` naming `spec_plan_review`. Prompt 07 rewrites that one function and no other. No other test here decides `approve`. Cover:
   - an Architect plan with an unmapped `AC-N` re-spawns the Architect with the report in its prompt and zero `cold_reviewer` spawns;
   - triage globs written and listed in producer prompts; mismatch parks at `routine`; `keep` keeps the workflow; `shift` sets `execute-plan` and the next producer is the Architect with no Analizer spawn;
   - `design_model` park bound to the latest planning `spec.md` version, options exactly `approve` / `revise` / `cancel`, zero `cold_reviewer` spawns, job returns with the run at `awaiting_human`;
   - `revise` (AC-10): the stub holds one `dispatch` note and two `message` notes, the second `message` added before the decision; after `revise` the next Architect prompt contains all three note texts, and the next passing pair re-opens `design_model`;
   - `cancel` (AC-10): as the `decision == "cancel"` branch of `_handle_adjudication_decision` does, the checkout path is passed to the git manager's `remove_worktree` and the run is updated with `status='cancelled'`, `phase='cancelled'`, `clear_worktree_path=True`, `closed=True`; no further spawn;
   - a parked run given a `run_message` re-parks with zero spawns (checked for `awaiting_design_model` and for one `genuine_fork` phase);
   - the window restarts at each resolved checkpoint, without `approve`: two Architect rounds fail preflight, the third passes and parks at `design_model`; a `revise` then runs a fourth Architect spawn (the window restarted at the revise) instead of opening a fork, and its `bounce_no` is 0 (the post-approve leg of the spec trace is tested in 07);
   - interview run (w1 rule): the stub holds an interview `spec.md` v1 with `created_by_spawn_id=None` and an approved `grill` bound to it; the Analizer's builder gets `spec_md=None` (the ratified text arrives in the brief), the Analizer output is saved as v2 with a non-null `created_by_spawn_id`, and `design_model` binds the Architect's version, never v1. Also: three malformed Analizer replies on that run open `awaiting_analysis_fork` with `artifact_version_id=None`;
   - F-C4: three preflight failures before approval open `awaiting_spec_plan_fork` (kind `genuine_fork`) with options exactly `revise` / `cancel` and signals `(7,)`, and its `revise` leads the next passing pair back to `awaiting_design_model`;
   - F-C3, spec_plan stage: three malformed Architect replies before approval open `awaiting_spec_plan_fork` (kind `genuine_fork`) with options exactly `revise` / `cancel` (no verdict exists, so verdict reviews latest is false) and signals `(7,)`, no version saved, run not failed;
   - F-C3, analysis: a malformed Architect reply saves no version and the next prompt carries the parse error; three malformed Analizer replies open `awaiting_analysis_fork` (kind `genuine_fork`) with options exactly `revise` / `cancel` and signals `(7,)`;
   - F-C5: three malformed `triage` replies in one job open `awaiting_triage_fork` (kind `genuine_fork`) with options exactly `revise` / `cancel` and signals `(7,)`, run not failed;
   - AC-18: an Architect spawn that ends non-`complete` (the scripted provider ends it `timed_out`) raises `BureauError`, which `step_once`'s existing handler turns into `status='failed'`, `phase='failed'`, run closed; no fork opens and no artifact version is saved;
   - no `grill` created; `bureau-lite` still refused.

## Checkpoint (green before 07)

Seams under test: `StepWorker.step_once` for a `feature` or `execute-plan` run (spawns made, checkpoints opened, run status and phase). Load `docs/conventions/tdd-seams.md` and mutation-verify (for example: remove the open-gate re-park, or skip `check_spec_plan`).

```bash
uv run ruff check .
uv run mypy src ops tests
env -u BUREAU_TEST_ADMIN_DATABASE_URL -u CI uv run pytest -v -rs tests/worker tests/rules
BUREAU_TEST_ADMIN_DATABASE_URL="${ADMIN_DSN:?set ADMIN_DSN, see AGENTS.md § 5}" uv run pytest -v -rs tests/worker tests/rules
env -u BUREAU_TEST_ADMIN_DATABASE_URL -u CI uv run pytest -rs tests/api tests/services tests/repositories tests/schema tests/providers/test_spawn_accounting.py tests/test_layering.py
BUREAU_TEST_ADMIN_DATABASE_URL="${ADMIN_DSN:?set ADMIN_DSN, see AGENTS.md § 5}" uv run pytest -rs tests/api tests/services tests/repositories tests/schema tests/providers/test_spawn_accounting.py tests/test_layering.py
git diff --exit-code 390a945 -- tests/api/test_interviews_mcp.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/api/test_mcp_and_e2e_build_review_cold.py tests/services/test_interviews_service.py tests/services/test_intake_routing_unit.py tests/worker/test_intake_guard_unit.py tests/providers/test_spawn_accounting.py tests/test_layering.py tests/schema/test_schema_catalog.py tests/repositories/test_job_leases.py
test "$(git diff -U0 390a945 -- tests/worker/test_cold_stager.py | command grep -E '^[+-]' | command grep -vE '^(\+\+\+|---) ')" = "+        phase: str | None = None,"
```

`ADMIN_DSN` is the local admin DSN from `AGENTS.md` § 5. Without the variable: 0 failed, 0 errors, every skip reason is `Postgres 17 test server unavailable`; the new test file is stub-only and does not skip. With it: 0 failed, 0 skipped. Both guard commands succeed; these runs cover the FR-11 guard tests, which stay green and unedited.

## Commit

Commit this prompt's work on the worktree branch. Do not push and do not open a pull request.
