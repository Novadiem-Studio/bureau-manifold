# 03 — bureau-manifold: `BuildHost` seam in the worker, no behaviour change (C1b-1)

Coder: The Systemsmith (model tier strong)
Execution-profile: role-default
Plan: `../06-build-workflows-and-risk-coverage.md` §2 C1; the run's `plan.md` Phase P1, C1b (split C1b-1); `spec.md` D-6; requirements and decisions in the run's `spec.md` (`plan.md` and `spec.md` are handed to you with this prompt and are not in the repository). Analog to mirror: `PlanningDriver`'s injected worker callables.
Reviewability: `worker/runner.py` (additive plus one verbatim move), new `worker/workflows/build_steps.py`, one test file. Stop if a `build-review-cold` behaviour or prompt byte would change.

Load `novadiem-engineering`, `AGENTS.md` and `project-context.md`. Work from the root of the run's worktree (base `14bbf42`). Line numbers below are as of `14bbf42`; earlier prompts move them, so find the symbol.

## Context

Two of the new drivers reuse `StepWorker`'s build steps: `BureauLiteDriver` (prompts 04 and 05) and `BugFixDriver` (prompts 08 and 09). `CodeReviewDriver` (prompt 07) takes no `BuildHost`. This prompt only exposes the steps. Prompts 04, 05, 08 and 09 consume the `BuildHost` contract exactly as built here.

## Binding rules (no exceptions)

- **No paid or metered calls of any kind.** No OpenRouter call, key read or balance read. No ElevenLabs. No live provider call and no real `claude` CLI, in tests or by hand. Every spawn in tests goes through `GuaranteedSpawnRunner` wrapping a stub `RuntimeProvider` that fails the test if it is touched where no spawn is expected. Read no key file or credential.
- **Public-repo cleanroom.** Tracked files and commit messages carry no personal machine paths, emails (the commit trailer's no-reply address is the only one), internal hostnames, private IPs or Claude web-app links. Invented fixtures only (`acme-org/atlas-service`, `worker@bureau.invalid`, `model-alpha-7`).
- **Layering.** `tests/test_layering.py` stays green and unedited: `src/bureau/rules/` is pure (no psycopg, subprocess, socket, http, mcp, fastapi); only `src/bureau/repositories/` imports psycopg or holds SQL.
- **Database.** Forward-only numbered migrations; never edit `0001`..`0005`. No SQL functions, triggers, procedures, views or `DO` blocks; `bigint generated always as identity` keys; no json/jsonb.
- **Never edit** `web/`, `.github/`, `docs/build-plan/`, `ops/`, `pyproject.toml`, `uv.lock`, `AGENTS.md`, `project-context.md`. No new dependency, MCP tool or REST route. No test is skipped, weakened or deleted beyond what this prompt names.
- **No delivery.** Commit on the run branch in the run worktree only. Never push; never open, ready or merge a pull request. The Conductor owns delivery and the Envoy merges.

## Do

1. New `worker/workflows/build_steps.py`: a `BuildHost` Protocol with `setup_delivery`, `run_coder_pass(run, project, *, bounce_no, feedback_notes, extra_context="")`, `run_local_gates`, `run_cold_review_pass`, `open_merge_checkpoint(run, project)`, `handle_merge_decision(run, project, *, heartbeat, terminal_check=None)`, `handle_adjudication_decision(run, project, *, park_phase="awaiting_adjudication")`, `park_for_human_escalation`, `open_checkpoint` (same keywords as `_open_checkpoint`), `count_prior_coder_spawns`, `cold_task_markdown`, `latest_task_brief`, `latest_failure_feedback(run) -> str`. Type the heartbeat with the `Heartbeat` Protocol in `workflows/planning.py`. It imports nothing from `runner.py`.
2. `worker/runner.py`, additive only:
   - public methods on `StepWorker` delegating to the private ones of the same name (`latest_failure_feedback` delegates to `_latest_failure_feedback`, unchanged);
   - `_handle_merge_decision`'s `heartbeat` annotation widens from `_LeaseHeartbeat` to the `Heartbeat` Protocol (its body calls only `heartbeat.assert_active()`, and `_LeaseHeartbeat` satisfies the Protocol). This is the one annotation change allowed; behaviour is unchanged;
   - `_run_coder_pass` gains `extra_context: str = ""`, appended to the prompt as `\nContext:\n{extra_context}\n` only when non-empty, after the rework block;
   - move the merge-checkpoint block at the end of `_drive_build_review_cold` (push, then the `external_action` checkpoint: lines 457-485, from `assert_wt = ...` to the closing parenthesis of the `_open_checkpoint(...)` call) into `_open_merge_checkpoint(run, project)`, verbatim apart from `current` becoming the `run` parameter, and call it from the same place. Line 456 (`heartbeat.assert_active()`) and line 486 (`return`) stay at the call site;
   - `_handle_merge_decision` gains `terminal_check: Callable[[Run, Project], None] | None = None`; `None` runs today's `verify_terminal_pairing` block unchanged, otherwise `terminal_check(run, project)` replaces that block only (SHA binding and HEAD-drift checks above it stay, `heartbeat.assert_active()` and `merge_pr` below it stay);
   - `_handle_adjudication_decision` gains `park_phase: str = "awaiting_adjudication"`, used in place of the literal in the open-checkpoint branch only.
   No new workflow is dispatched; the "scheduled for Milestone 3" refusal stays.
3. New `tests/worker/test_build_steps_seam.py`: `extra_context=""` leaves the coder prompt byte-identical and a non-empty value is appended; `terminal_check=None` still calls `verify_terminal_pairing`; `park_phase` omitted parks an open fork at `awaiting_adjudication`; `park_phase="awaiting_boundary_adjudication"` parks it there; the module holds `host: BuildHost = worker` so mypy checks conformance. Any `finish_spawn` fake in a test file this prompt creates or extends takes `actual_model: str | None = None` as a keyword after `usage` from the start: prompt 11 adds that keyword to `SpawnStore.finish_spawn`, and `GuaranteedSpawnRunner.execute` then always passes it.
4. Append the module to `PLANNING_TEST_MODULES`.

## Files you may touch

`src/bureau/worker/runner.py`, `src/bureau/worker/workflows/build_steps.py`, `tests/worker/test_build_steps_seam.py`, `tests/test_no_live_provider.py` (module lines only).

Anything else: stop and report.

## Checkpoint (green before the next prompt)

Seams under test: `BuildHost` public methods on `StepWorker`; the unedited `build-review-cold` e2e

Load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify these seam tests before handoff (break the guarded behaviour, see red, restore, rerun green).

```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
BUREAU_TEST_ADMIN_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres uv run pytest tests/worker/test_build_steps_seam.py tests/api/test_mcp_and_e2e_build_review_cold.py tests/worker/test_spawn_phase_build_review_cold.py tests/worker/test_sandbox_seams.py tests/worker/test_planning_producer_unit.py tests/test_no_live_provider.py -v -rs
```

With a Postgres 17 server on that DSN (see `00-index.md`, or start one: `docker run -d --rm --name bureau3b-pg -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:5432:5432 postgres:17`): 0 failed, 0 errors, 0 skipped. Without a server and with `CI` unset, Postgres-backed tests skip with `Postgres 17 test server unavailable`; a skipped test is not a passed one. Without one, report the exact pass and skip counts and say which tests did not run; the phase gate runs them. The existing guard tests must pass unedited; they are the proof the move changed nothing.

Then `git add` your files and run the guard checks, which compare the tree with `14bbf42` (new files are seen only once added). Every command must exit 0.

```bash
git diff --exit-code 14bbf42 -- tests/api/test_mcp_and_e2e_build_review_cold.py tests/providers/test_spawn_accounting.py tests/test_layering.py tests/schema/test_schema_catalog.py tests/repositories/test_job_leases.py tests/rules/test_rules_unit.py tests/worker/test_spawn_phase_build_review_cold.py tests/worker/test_planning_e2e.py tests/worker/test_sandbox_seams.py tests/ops/test_run_report.py tests/api/test_validation_errors.py tests/api/test_interviews_mcp.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/services/test_interviews_service.py tests/services/test_intake_routing_unit.py tests/worker/test_intake_guard_unit.py
test -z "$(git diff -U0 14bbf42 -- tests/test_no_live_provider.py | command grep -E '^[+-]' | command grep -vE '^(\+\+\+|---) ' | command grep -vE '^\+    "tests/[a-z0-9_/]+\.py",$')"
git diff --exit-code 14bbf42 -- tests/worker/test_cold_stager.py tests/worker/test_conductor_unit.py tests/worker/test_cold_artifact_review.py
git diff --exit-code 14bbf42 -- tests/worker/test_planning_producer_unit.py
git diff --exit-code 14bbf42 -- docs/spec.md
```

```bash
test -z "$(git diff 14bbf42 -- . ':(exclude)uv.lock' | command grep -nEi 'claude[.]ai|/[U]sers/|/home/[a-z]|@gmail\.|@[n]ovadiem|\b(10|192\.168|172\.(1[6-9]|2[0-9]|3[01]))\.[0-9]+\.[0-9]+')"
```

## Commit

Read the message against the cleanroom rule, then commit on the run branch. Subject: `Expose build steps through a BuildHost seam`. Last line:

```text
Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
```

(or your own model's trailer line). Do not push. Hand off with the commands run, their pass/skip counts, the mutation results and anything you did not verify.
