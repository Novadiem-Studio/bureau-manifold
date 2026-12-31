# 09 — bureau-manifold: `bug-fix` fix stage, evidence review and merge (C2d)

Coder: The Systemsmith (model tier strong)
Execution-profile: role-default
Plan: `../06-build-workflows-and-risk-coverage.md` §2 C2; the run's `plan.md` Phase P2, C2d and Integration gate P2; `spec.md` "Workflow phase machines" (`bug-fix`), D-7, AC-9, AC-10, AC-19; requirements and decisions in the run's `spec.md` (`plan.md` and `spec.md` are handed to you with this prompt and are not in the repository). Analog to mirror: `StepWorker._drive_build_review_cold`.
Reviewability: `worker/workflows/bug_fix.py`, dispatch in `runner.py`, one new e2e file and additions to two test files. Stop if `verify_terminal_pairing` or the stager would need an edit.

Load `novadiem-engineering`, `AGENTS.md` and `project-context.md`. Work from the root of the run's worktree (base `14bbf42`). Line numbers below are as of `14bbf42`; earlier prompts move them, so find the symbol.

## Context

Prompt 08 built `rules/bug_fix.py` and the repro stage, which raises "bug-fix fix stage pending" at `coding`. `BuildHost` gives `run_coder_pass(extra_context=)`, `run_local_gates`, `cold_task_markdown`, `open_merge_checkpoint`, `handle_merge_decision(terminal_check=)`, `handle_adjudication_decision`.

## Binding rules (no exceptions)

- **No paid or metered calls of any kind.** No OpenRouter call, key read or balance read. No ElevenLabs. No live provider call and no real `claude` CLI, in tests or by hand. Every spawn in tests goes through `GuaranteedSpawnRunner` wrapping a stub `RuntimeProvider` that fails the test if it is touched where no spawn is expected. Read no key file or credential.
- **Public-repo cleanroom.** Tracked files and commit messages carry no personal machine paths, emails (the commit trailer's no-reply address is the only one), internal hostnames, private IPs or Claude web-app links. Invented fixtures only (`acme-org/atlas-service`, `worker@bureau.invalid`, `model-alpha-7`).
- **Layering.** `tests/test_layering.py` stays green and unedited: `src/bureau/rules/` is pure (no psycopg, subprocess, socket, http, mcp, fastapi); only `src/bureau/repositories/` imports psycopg or holds SQL.
- **Database.** Forward-only numbered migrations; never edit `0001`..`0005`. No SQL functions, triggers, procedures, views or `DO` blocks; `bigint generated always as identity` keys; no json/jsonb.
- **Never edit** `web/`, `.github/`, `docs/build-plan/`, `ops/`, `pyproject.toml`, `uv.lock`, `AGENTS.md`, `project-context.md`. No new dependency, MCP tool or REST route. No test is skipped, weakened or deleted beyond what this prompt names.
- **No delivery.** Commit on the run branch in the run worktree only. Never push; never open, ready or merge a pull request. The Conductor owns delivery and the Envoy merges.

## Do

1. Phases `coding`, `local_gates`, `cold_review`, `awaiting_adjudication`, `awaiting_merge_approval` (replace the pending refusal). No coder spawn without a red `repro` gate run on record; a resume in `coding` without one goes back to `repro`.
2. `coding`: `host.run_coder_pass(..., extra_context=coder_repro_context(repro_md))`; dirty-tree results bounce as BRC does.
3. `local_gates`: `host.run_local_gates`; then require clean and unchanged HEAD (`BureauError` naming gate leftovers); then run the repro through `sandbox.run_gate` at HEAD and record it as `repro`; then the same check (`BureauError` naming repro leftovers). Still red or a gate red bounces with the log tail; budget and exhaustion fork as in BRC.
4. `cold_review`: packet is exactly `diff.patch`, `task.md`, `repro.md`, `red_green.md` through `run_cold_diff_review(phase="cold_review")`. `task.md` = `host.cold_task_markdown(run)` plus two fixed lines: block when the red log in `red_green.md` does not show the stated expected failure; block when no regression test is added. `red_green.md` = `compose_red_green_md` over the latest red `repro` gate run (the starting HEAD) and the green one at HEAD, `expected_failure` from `repro.md`. Record `build_diff` at HEAD bound to `diff.patch`; BLOCKED bounces.
5. Passing: `host.open_merge_checkpoint`. Merge: `host.handle_merge_decision(..., terminal_check=...)` calling `verify_terminal_pairing` with required gates = the project gate names (or `git-diff-check` when there are none) plus `repro`.
6. `runner.py`: dispatch `bug-fix`; remove the "scheduled for Milestone 3" branch entirely. Keep a fail-closed `else` for an unknown workflow only if typing needs it.
7. New `tests/worker/test_bug_fix_e2e.py` (AC-9, AC-10, Postgres 17, local bare origin, scripted provider): red at start with a `repro` gate row; coder commits fix plus test; green at HEAD; packet file set; staged `red_green.md` equals `compose_red_green_md` over the stored gate runs; verdict at HEAD; approved merge calls `merge_pr` once.
8. `test_bug_fix_unit.py`: terminal check with HEAD gate runs lacking `repro` raises `GatePairingError`; still-red repro bounces; leftovers cases; drop the "pending" expectation. `test_workflow_dispatch.py`: all six workflows reach their driver, none raises a Milestone 3 refusal, each new driver refuses an unknown phase without spawning. Any `finish_spawn` fake in a test file this prompt creates or extends takes `actual_model: str | None = None` as a keyword after `usage` from the start: prompt 11 adds that keyword to `SpawnStore.finish_spawn`, and `GuaranteedSpawnRunner.execute` then always passes it.
9. Append `tests/worker/test_bug_fix_e2e.py` to `PLANNING_TEST_MODULES`.

## Files you may touch

`src/bureau/worker/workflows/bug_fix.py`, `src/bureau/worker/runner.py`, `tests/worker/test_bug_fix_e2e.py`, `tests/worker/test_bug_fix_unit.py`, `tests/worker/test_workflow_dispatch.py`, `tests/test_no_live_provider.py` (module lines only).

Anything else: stop and report.

## Checkpoint (green before the next prompt)

Seams under test: `StepWorker.step_once` end to end for `bug-fix` (gate rows, review packet, merge call); six-workflow dispatch

Load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify these seam tests before handoff (break the guarded behaviour, see red, restore, rerun green).

```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
BUREAU_TEST_ADMIN_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres uv run pytest tests/worker/test_bug_fix_e2e.py tests/worker/test_bug_fix_unit.py tests/worker/test_workflow_dispatch.py tests/api/test_mcp_and_e2e_build_review_cold.py tests/test_no_live_provider.py -v -rs
```

With a Postgres 17 server on that DSN (see `00-index.md`, or start one: `docker run -d --rm --name bureau3b-pg -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:5432:5432 postgres:17`): 0 failed, 0 errors, 0 skipped. Without a server and with `CI` unset, Postgres-backed tests skip with `Postgres 17 test server unavailable`; a skipped test is not a passed one. Without one, report the exact pass and skip counts and say which tests did not run; the phase gate runs them. Every test in `test_bug_fix_e2e.py` needs the server.

Then `git add` your files and run the guard checks, which compare the tree with `14bbf42` (new files are seen only once added). Every command must exit 0.

```bash
git diff --exit-code 14bbf42 -- tests/api/test_mcp_and_e2e_build_review_cold.py tests/providers/test_spawn_accounting.py tests/test_layering.py tests/schema/test_schema_catalog.py tests/repositories/test_job_leases.py tests/rules/test_rules_unit.py tests/worker/test_spawn_phase_build_review_cold.py tests/worker/test_planning_e2e.py tests/worker/test_sandbox_seams.py tests/ops/test_run_report.py tests/api/test_validation_errors.py tests/api/test_interviews_mcp.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/services/test_interviews_service.py tests/services/test_intake_routing_unit.py tests/worker/test_intake_guard_unit.py
test -z "$(git diff -U0 14bbf42 -- tests/test_no_live_provider.py | command grep -E '^[+-]' | command grep -vE '^(\+\+\+|---) ' | command grep -vE '^\+    "tests/[a-z0-9_/]+\.py",$')"
git diff --exit-code 14bbf42 -- tests/worker/test_cold_stager.py tests/worker/test_conductor_unit.py tests/worker/test_cold_artifact_review.py
diff <(git diff -U0 14bbf42 -- tests/worker/test_planning_producer_unit.py | command grep -E '^[+-]' | command grep -vE '^(\+\+\+|---) ') <(git show 14bbf42:tests/worker/test_planning_producer_unit.py | sed -n '1090,1100p' | sed 's/^/-/')
diff <(git show 14bbf42:docs/spec.md | sed '57d') <(sed '57d' docs/spec.md)
test "$(sed -n 57p docs/spec.md)" = '- **FR-7 (Committed-Repo Integration Gate & SHA Pairing):** `integration.py` resolves test/lint/typecheck gates from `base_sha` + `project_gates`, never from coder claims. Unlocking merge requires `gate_runs.head_sha == verdicts.git_head_sha == branch HEAD` with both green, except in `bureau-lite`, where green gates at branch HEAD plus a passing phase-boundary coverage check (every commit since `base_sha` scanned, every risk-flagged commit covered by a passing cold verdict) replace the verdict at HEAD; the accepted cost is that the merged tree is not always the reviewed tree.'
```

```bash
test -z "$(git diff 14bbf42 -- . ':(exclude)uv.lock' | command grep -nEi 'claude[.]ai|/[U]sers/|/home/[a-z]|@gmail\.|@[n]ovadiem|\b(10|192\.168|172\.(1[6-9]|2[0-9]|3[01]))\.[0-9]+\.[0-9]+')"
```

## Commit

Read the message against the cleanroom rule, then commit on the run branch. Subject: `Finish bug-fix with evidence review and gated merge`. Last line:

```text
Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
```

(or your own model's trailer line). Do not push. Hand off with the commands run, their pass/skip counts, the mutation results and anything you did not verify.

## Integration gate P2 (checkpoint 04)

This prompt closes Phase P2. After the commit, run the whole gate. The Conductor then pushes the phase to the PR head and requires CI green there; you do not push.

```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
BUREAU_TEST_ADMIN_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres uv run pytest tests/api/test_run_create_targets.py tests/worker/test_git_commit_ops.py tests/worker/test_code_review_e2e.py tests/rules/test_bug_fix_rules.py tests/worker/test_bug_fix_unit.py tests/worker/test_bug_fix_e2e.py tests/worker/test_workflow_dispatch.py -v -rs
BUREAU_TEST_ADMIN_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres uv run pytest -v -rs
```

Full suite expected: 0 failed, 0 errors, 0 skipped, 1 deselected.

Then rerun the guard checks and the cleanroom check above, plus the commit-message and scope checks:

```bash
test -z "$(git log 14bbf42..HEAD --format=%B | command grep -nEi 'claude[.]ai|/[U]sers/|/home/[a-z]|@gmail\.|@[n]ovadiem|\b(10|192\.168|172\.(1[6-9]|2[0-9]|3[01]))\.[0-9]+\.[0-9]+')"
```

```bash
allowed='migrations/0006_commit_scans.sql
src/bureau/models.py
src/bureau/rules/risk_surfaces.py
src/bureau/rules/coverage.py
src/bureau/rules/pairing.py
src/bureau/repositories/protocols.py
src/bureau/repositories/postgres.py
src/bureau/worker/git_ops.py
src/bureau/worker/runner.py
src/bureau/worker/workflows/build_steps.py
src/bureau/worker/workflows/bureau_lite.py
tests/rules/test_risk_scan.py
tests/rules/test_phase_coverage.py
tests/repositories/test_commit_scan_store.py
tests/worker/test_git_commit_ops.py
tests/worker/test_bureau_lite_unit.py
tests/worker/test_bureau_lite_e2e.py
tests/worker/test_workflow_dispatch.py
tests/worker/test_build_steps_seam.py
tests/worker/test_planning_producer_unit.py
tests/test_no_live_provider.py
docs/spec.md
src/bureau/services/control_plane.py
src/bureau/api/app.py
src/bureau/api/mcp_server/tools.py
src/bureau/api/mcp_server/server.py
src/bureau/api/mcp_server/guide.py
src/bureau/rules/bug_fix.py
src/bureau/worker/workflows/code_review.py
src/bureau/worker/workflows/bug_fix.py
tests/api/test_run_create_targets.py
tests/worker/test_code_review_e2e.py
tests/rules/test_bug_fix_rules.py
tests/worker/test_bug_fix_unit.py
tests/worker/test_bug_fix_e2e.py'
extra="$(git diff --name-only 14bbf42 -- . ':(exclude)docs/plans/todo/06-build-workflows-and-risk-coverage' | command grep -vxF -e "$allowed")"
test -z "$extra" || { echo "out of scope: $extra"; false; }
```

The scope check leaves out this prompt folder, which the Conductor commits as the build's input.
