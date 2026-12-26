# 07 — bureau-manifold: planning driver, review half

Coder: The Systemsmith (model tier strong)
Execution-profile: role-default
Plan: `../05-planning-workflows-and-ast-preflight.md` §2 (workflows chunk) and §3, `docs/spec.md` FR-3, FR-5, project `AC-8`, project `AC-9`. Analogs to mirror: `_run_cold_review_pass` and `_handle_adjudication_decision` in `src/bureau/worker/runner.py`.
Acceptance: AC-4 (rest), AC-8 (unit), AC-10 (approve reaches the cold review), AC-11 (no worker `grill`), AC-14, AC-17 (rest: F-C1, F-C2, F-C6, and F-C3 / F-C4 at the prompts stage), AC-18 (adjudicate, malformed Spellwright replies, a bad cold verdict still failing the run) (run-local).
Reviewability: `src/bureau/worker/workflows/planning.py`, one new test (`tests/worker/test_planning_review_unit.py`), and in `tests/worker/test_planning_producer_unit.py` only the rewrite of `test_design_model_approve_leaves_the_gate` plus any stub-store or scripted-provider support that one function needs (no other 06 test changes). No SQL, no new store method, no change to the stager, rules or `src/bureau/worker/runner.py`. Stop if one seems needed.

Load `novadiem-engineering`, `AGENTS.md`, `project-context.md`. Scripted stub provider only. No push.

Prerequisites: `check_prompts` (01); `overrule_findings` (02); `Conductor.adjudicate` returning `routes` of `code`, `route`, `overrule_reason`, `signals` (03); `run_cold_artifact_review` (04); builders, parsers, `bounce_window_exhausted`, `fork_options` (05); the driver from 06, with its bounce window (from the last resolved checkpoint or run creation, at most 3 spawns per producer role, `bounce_no` = that role's spawns already in the window), open-gate re-park (phase to kind: `routine`, `design_model`, `genuine_fork`), `design approved` rule (latest `design_model` resolved `approve`), and its planning-version rule: "latest primary version" is the latest `artifact_versions` row of that name with `created_by_spawn_id` not null, so an interview draft of `spec.md` is never reviewed, bound or compared.

## Do

Replace 06's interim raise and add these rows:

| Phase | Work | Next |
|---|---|---|
| `spec_plan_review` | cold review `spec_plan`; BLOCKED goes to adjudication | `prompts`, `architecture`, or `awaiting_spec_plan_fork` |
| `awaiting_spec_plan_fork` | all causes | `revise` to `architecture`; `accept` to `prompts` (guarded); `cancel` |
| `prompts` | Spellwright spawn, save `prompt`/`prompts.md`, `check_prompts`; rework on failure in its own window | `prompts_review`, or `awaiting_prompts_fork` |
| `prompts_review` | cold review `prompts`; BLOCKED goes to adjudication | `planning_complete`, `prompts`, or `awaiting_prompts_fork` |
| `awaiting_prompts_fork` | all causes | `revise` to `prompts`; `accept` to `planning_complete` (guarded); `cancel` |
| `planning_complete` | remove the checkout; `status='complete'`, `phase='planning_complete'`, `worktree_path` cleared, `closed_at` set | none |

1. **Cold review.** Write the latest texts to a temp dir under `stage_root`. `spec_plan` inputs: `spec.md`, `plan.md`, `task.md` (`compose_cold_task_md(run.title, *task_inputs(run.id))`), primary `spec.md`. `prompts` inputs: `prompts.md`, `spec.md`, `plan.md`, primary `prompts.md`. Route `cold_reviewer` with `resolve_role_model` (no bounce), `attempt_no` = prior `cold_reviewer` spawns plus one, `phase` = the review phase. Nothing from the external context bridge enters the packet. `record_verdict` with `review_mode`, the primary's version id and `diff_sha=outcome.diff_sha`. `APPROVED` and `APPROVED_WITH_WARNINGS` advance with no Conductor call. A cold review never runs before design approval, and never on a version that failed preflight. Fail-closed as today: a reviewer spawn that ends non-`complete`, or a verdict that fails parsing or manifest checks (`PacketIntegrityError`), fails the job and the run; it is not rework and opens no fork.
2. **Adjudication** (run phase is the review phase). `Conductor.adjudicate`, retried in the same job up to `CONDUCTOR_ATTEMPTS` on `ConductorOutputError` only, then F-C6. Apply in this order: (a) persist every `overrule` with `overrule_findings` and its reason, before anything else; (b) any `fork`: open the stage fork (F-C1) with the union of signals and stop; (c) else any `fix`: rework the producer with notes naming only the `fix`-routed findings, subject to the window; (d) else advance.
3. **Verdict reviews latest** means: the stage's most recent verdict is `BLOCKED` and bound to the stage's latest primary version.
4. **Forks.** Open every stage fork with the borrowed `open_checkpoint(kind="genuine_fork", ...)`, never `routine` (06's open-gate rule reads the latest checkpoint of the phase's kind, and `routine` belongs to the triage gate). Bind the latest primary planning version, or `artifact_version_id=None` when none exists yet (a prompts fork before any `prompts.md` was saved); options from `fork_options(cause, verdict_reviews_latest)`, computed once at open. Signals: F-C1 the reply's union (each signal once); every other cause `(7,)`. An exhausted window takes the cause of the round that needed the fourth spawn (`fix` route F-C2, malformed reply F-C3, preflight F-C4). `revise` after F-C1, F-C2 or F-C6 reworks with the still-`raised` blockers and every note; after F-C3 it reruns the producer; after F-C4 it reruns with the preflight report rebuilt from the latest versions.
5. **Guarded `accept`.** Re-read stored state: the fork's bound version is the latest primary, verdict reviews latest holds, and (spec_plan stage) design is approved. Otherwise raise `InvalidRequestError` before any write. If it holds, `overrule_findings` on the still-`raised` blockers with reason `operator accepted at checkpoint <seq_no>`, then advance. An overruled finding is never sent back as rework.
6. **Spellwright.** Same spawn rules as the other producers (`role="spellwright"`, read-only checkout, saved as `prompt`/`prompts.md` with `created_by_spawn_id` = the Spellwright spawn's record id, even when unchanged). A `ProducerOutputError` reply saves nothing and counts in the window, as in 06.
7. No delivery transport call anywhere. No `grill` checkpoint.
8. **Update 06's one approve test.** In `tests/worker/test_planning_producer_unit.py`, rewrite `test_design_model_approve_leaves_the_gate` (the only 06 test that decides `approve`; it asserted the interim raise you just removed, so it goes red without this edit). Script a `cold_reviewer` that answers `APPROVED` for both modes (manifest computed from `spec.cwd`, like the reviewer in `tests/api/test_mcp_and_e2e_build_review_cold.py`) and a Spellwright that returns conforming `prompts_md`. Assert: no `InvalidRequestError`; the first spawn after `approve` is exactly one `cold_reviewer` with `phase='spec_plan_review'`; its verdict has `review_mode='spec_plan'` and binds the `spec.md` version the `design_model` checkpoint bound. Change no other 06 test.
9. New `tests/worker/test_planning_review_unit.py` (stubs, no database). Finding codes in scripted verdicts match the verdict pattern (lowercase, for example `spec-gap-1`). Cover:
   - the `cold_reviewer` verdict is bound to the conforming spec version; a Spellwright reply with an unmarked "merge the PR" unit gets zero `cold_reviewer` spawns and a rework carrying the report;
   - window trace, post-approve leg: two `design_model` revises (three Architect spawns in total), then `approve`, then a `spec_plan` block routed `fix`: the Architect rework runs (first spawn in the window the approve opened, `bounce_no` 0) and no fork opens;
   - D-8, each alone: all-`overrule` marks every routed finding `overruled` with its reason and advances to `prompts`; `fix` reworks; `fork` opens a `genuine_fork` whose signals are the union of the reply's (two blockers with signals `[2, 5]` and `[5, 7]` give `{2, 5, 7}`), options `revise` / `accept` / `cancel`;
   - D-8, mixed: `fix` + `overrule` persists every overrule reason before the rework spawn opens and the notes name only `fix` codes; `fork` + `overrule` persists the reasons and opens the fork;
   - spec_plan stage, F-C4 (no `accept`): after design approval, block, `fix`, then three Architect reworks that each fail preflight open `awaiting_spec_plan_fork` (kind `genuine_fork`, signals `(7,)`) with options exactly `revise` / `cancel`; a forced `accept` through a stub that skips option validation raises `InvalidRequestError`, writes no `overruled` finding, opens no Spellwright spawn and leaves the run not `complete`;
   - spec_plan stage, F-C2: approve, then block / `fix` / passing rework three times, then a fourth block routed `fix`, opens the fork with `revise` / `accept` / `cancel`; `accept` overrules the still-`raised` blockers with `operator accepted at checkpoint <seq_no>` and enters `prompts`;
   - prompts stage, case 1, F-C4 (no `accept`): Spellwright v1 passes, `prompts` block, `fix`, then two Spellwright reworks that each fail preflight (spawns 2 and 3 in the window) open `awaiting_prompts_fork` (kind `genuine_fork`, signals `(7,)`) with options exactly `revise` / `cancel`;
   - prompts stage, case 2, forced `accept` on that fork (stub skipping option validation): raises `InvalidRequestError`, writes no `overruled` finding, the run is not `complete` and never reaches `planning_complete`;
   - prompts stage, case 3, F-C2: Spellwright v1, then block / `fix` / passing rework until a block would need a fourth Spellwright spawn; the fork offers `revise` / `accept` / `cancel`, and `accept` overrules with the reason above and ends at `planning_complete`;
   - F-C3, prompts stage: three malformed Spellwright replies open `awaiting_prompts_fork` (kind `genuine_fork`, signals `(7,)`, `artifact_version_id=None` because no planning `prompts.md` exists yet) with options exactly `revise` / `cancel`, save no `prompts.md`, and leave the run not failed;
   - F-C3 after a block: Spellwright v1, `prompts` block, `fix`, then two malformed replies exhaust the window; no version was saved, so verdict reviews latest holds and the fork offers `revise` / `accept` / `cancel`;
   - F-C6: three malformed `adjudicate` replies open the stage fork with `revise` / `accept` / `cancel`, signals `(7,)`, run not failed;
   - AC-18 fail-closed: a scripted `cold_reviewer` reply whose `diff_sha` is not the primary's SHA-256 raises `PacketIntegrityError`, which `step_once`'s existing `BureauError` handler turns into `status='failed'`, `phase='failed'`; no fork opens and no `conductor` spawn follows the review;
   - approval at `prompts_review` ends at `planning_complete`, checkout removed, zero calls on a recording delivery transport, no `grill` across the whole run.

## Checkpoint (green before 08)

Seams under test: `StepWorker.step_once` across the review phases (verdicts recorded, findings overruled, checkpoints and options, terminal state). Load `docs/conventions/tdd-seams.md` and mutation-verify (for example: remove the `accept` guard, or persist overrules after the fork).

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
