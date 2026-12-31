# 07 — bureau-manifold: `CodeReviewDriver`, read-only diff audit (C2b)

Coder: The Systemsmith (model tier strong)
Execution-profile: role-default
Plan: `../06-build-workflows-and-risk-coverage.md` §2 C2; the run's `plan.md` Phase P2, C2b; `spec.md` "Workflow phase machines" (`code-review`), D-8, D-9, AC-11, AC-19; requirements and decisions in the run's `spec.md` (`plan.md` and `spec.md` are handed to you with this prompt and are not in the repository). Analog to mirror: `StepWorker._run_cold_review_pass`.
Reviewability: new `worker/workflows/code_review.py`, dispatch and two guards in `runner.py`, one new e2e file. Stop if the stager or a serializer would need an edit.

Load `novadiem-engineering`, `AGENTS.md` and `project-context.md`. Work from the root of the run's worktree (base `14bbf42`). Line numbers below are as of `14bbf42`; earlier prompts move them, so find the symbol.

## Context

`run_create` now stores a target in `runs.branch` / `runs.pr_number` and `capture_target_diff` exists (prompt 06). `run_cold_diff_review` is reused unchanged; findings already return through `run_get` and `GET /v1/runs/{slug}`. Dispatch today: planning workflows, `bureau-lite`, `build-review-cold`, and a "Milestone 3" refusal for `bug-fix` and `code-review`. `StepWorker.handle_merge_decision` (prompt 03's public delegate to `_handle_merge_decision`, heartbeat typed with the `Heartbeat` Protocol) exists; the driver does not use it, but its merge-refusal test calls it.

## Binding rules (no exceptions)

- **No paid or metered calls of any kind.** No OpenRouter call, key read or balance read. No ElevenLabs. No live provider call and no real `claude` CLI, in tests or by hand. Every spawn in tests goes through `GuaranteedSpawnRunner` wrapping a stub `RuntimeProvider` that fails the test if it is touched where no spawn is expected. Read no key file or credential.
- **Public-repo cleanroom.** Tracked files and commit messages carry no personal machine paths, emails (the commit trailer's no-reply address is the only one), internal hostnames, private IPs or Claude web-app links. Invented fixtures only (`acme-org/atlas-service`, `worker@bureau.invalid`, `model-alpha-7`).
- **Layering.** `tests/test_layering.py` stays green and unedited: `src/bureau/rules/` is pure (no psycopg, subprocess, socket, http, mcp, fastapi); only `src/bureau/repositories/` imports psycopg or holds SQL.
- **Database.** Forward-only numbered migrations; never edit `0001`..`0005`. No SQL functions, triggers, procedures, views or `DO` blocks; `bigint generated always as identity` keys; no json/jsonb.
- **Never edit** `web/`, `.github/`, `docs/build-plan/`, `ops/`, `pyproject.toml`, `uv.lock`, `AGENTS.md`, `project-context.md`. No new dependency, MCP tool or REST route. No test is skipped, weakened or deleted beyond what this prompt names.
- **No delivery.** Commit on the run branch in the run worktree only. Never push; never open, ready or merge a pull request. The Conductor owns delivery and the Envoy merges.

## Do

1. New `worker/workflows/code_review.py`: `CodeReviewDriver(store, spawn_runner, git, stage_root, task_inputs)` with `drive`. No `BuildHost`; no store or git call in the constructor. `StepWorker` passes `self._task_inputs` as it does for `PlanningDriver`.
2. `queued` then `code_review`: `capture_target_diff`; a missing target raises `InvalidRequestError`; an empty diff raises `InvalidRequestError`; save `kind="diff"`, `name="review.patch"` with `git_base_sha` = merge base and `git_head_sha` = target tip; record `base_sha` / `head_sha` on the run; stage `diff.patch` and `task.md`; `run_cold_diff_review`; `record_verdict(review_mode="code_review", artifact_version_id=<review.patch>, git_head_sha=<target tip>)`; close `complete` with `closed=True`, APPROVED or BLOCKED alike. No issue, branch, PR, worktree or checkpoint. Any other phase raises `InvalidRequestError` with no spawn.
3. `task.md` = `compose_cold_task_md(run.title, *task_inputs(run.id))` (`rules/interview.py`), a blank line, `Target: branch <name>` or `Target: PR #<n>` with merge base and tip as 8-char SHAs, a blank line, `Review the diff for correctness, security and missing tests; report findings.`
4. `runner.py`: dispatch `code-review` (the refusal now covers only `bug-fix`). Guard 1: first statement of `_handle_merge_decision`, raise `InvalidRequestError("code-review runs never merge")` when `run.workflow == "code-review"`. Guard 2: in the `shift_workflow` branch of `_apply_inbox_commands` (lines 291-297), before `update_run_state`, raise `InvalidRequestError("shift_workflow does not apply to code-review")` when the run's workflow or the target is `code-review`.
5. New `tests/worker/test_code_review_e2e.py` (AC-11, Postgres 17, local bare origin): branch and PR (`refs/pull/<n>/head`) targets; APPROVED and BLOCKED both close `complete`; a `DeliveryTransport` fake whose every method fails the test; worktrees root empty; mirror `refs/heads/*` unchanged; stale-ref case end to end; verdict, findings and target `branch` / `pr_number` through MCP `run_get` and `GET /v1/runs/{slug}`; empty diff fails the run; `test_merge_refused_for_code_review`: seed an approved `external_action` checkpoint through the store, then call the worker's merge-decision handler directly, `worker.handle_merge_decision(run, project, heartbeat=<stub whose assert_active does nothing>)` (the `BuildHost` delegate from prompt 03). Do not go through `step_once`: `CodeReviewDriver` refuses the unknown phase first and Guard 1 is never reached. Assert the raised `InvalidRequestError`'s message equals `"code-review runs never merge"` exactly (`str(exc_info.value) == ...`; without Guard 1 a different `InvalidRequestError` fires, so only the exact text proves the guard) and `merge_pr` has zero calls; `test_worker_refuses_shift_workflow_for_code_review` (command appended through the store, `step_once` fails the run, `runs.workflow` unchanged).
6. Extend `tests/worker/test_workflow_dispatch.py` for `code-review`; `bug-fix` stays refused. Any `finish_spawn` fake in a test file this prompt creates or extends takes `actual_model: str | None = None` as a keyword after `usage` from the start: prompt 11 adds that keyword to `SpawnStore.finish_spawn`, and `GuaranteedSpawnRunner.execute` then always passes it.
7. Append `tests/worker/test_code_review_e2e.py` to `PLANNING_TEST_MODULES`.

## Files you may touch

`src/bureau/worker/workflows/code_review.py`, `src/bureau/worker/runner.py`, `tests/worker/test_code_review_e2e.py`, `tests/worker/test_workflow_dispatch.py`, `tests/test_no_live_provider.py` (module lines only).

Anything else: stop and report.

## Checkpoint (green before the next prompt)

Seams under test: `StepWorker.step_once` for `code-review`; the run detail on MCP and REST

Load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify these seam tests before handoff (break the guarded behaviour, see red, restore, rerun green).

```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
BUREAU_TEST_ADMIN_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres uv run pytest tests/worker/test_code_review_e2e.py tests/worker/test_workflow_dispatch.py tests/worker/test_sandbox_seams.py tests/api/test_mcp_and_e2e_build_review_cold.py tests/test_no_live_provider.py -v -rs
```

With a Postgres 17 server on that DSN (see `00-index.md`, or start one: `docker run -d --rm --name bureau3b-pg -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:5432:5432 postgres:17`): 0 failed, 0 errors, 0 skipped. Without a server and with `CI` unset, Postgres-backed tests skip with `Postgres 17 test server unavailable`; a skipped test is not a passed one. Without one, report the exact pass and skip counts and say which tests did not run; the phase gate runs them. Every test in `test_code_review_e2e.py` needs the server.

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

Read the message against the cleanroom rule, then commit on the run branch. Subject: `Drive code-review as a read-only cold audit`. Last line:

```text
Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
```

(or your own model's trailer line). Do not push. Hand off with the commands run, their pass/skip counts, the mutation results and anything you did not verify.
