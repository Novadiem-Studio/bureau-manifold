# 04 — bureau-manifold: `BureauLiteDriver` up to the phase boundary (C1b-2)

Coder: The Systemsmith (model tier strong)
Execution-profile: role-default
Plan: `../06-build-workflows-and-risk-coverage.md` §2 C1; the run's `plan.md` Phase P1, C1b (split C1b-2); `spec.md` "Workflow phase machines" (`bureau-lite`), D-1, D-2, D-5; requirements and decisions in the run's `spec.md` (`plan.md` and `spec.md` are handed to you with this prompt and are not in the repository). Analog to mirror: `StepWorker._drive_build_review_cold`.
Reviewability: new `worker/workflows/bureau_lite.py`, a few lines of dispatch in `runner.py`, three new test files, one block deletion. Stop before building any merge path: that is prompt 05.

Load `novadiem-engineering`, `AGENTS.md` and `project-context.md`. Work from the root of the run's worktree (base `14bbf42`). Line numbers below are as of `14bbf42`; earlier prompts move them, so find the symbol.

## Context

Built already: the pure rules (`rules/risk_surfaces.py`, `rules/coverage.py`), the commit scan store, the git helpers, and `BuildHost` in `workflows/build_steps.py`. `host.setup_delivery` leaves the run in phase `coding`; the coder pass leaves it in `local_gates`. Analogs: `StepWorker._drive_build_review_cold` (loop, bounces, park), `PlanningDriver` (a driver class given worker callables).

## Binding rules (no exceptions)

- **No paid or metered calls of any kind.** No OpenRouter call, key read or balance read. No ElevenLabs. No live provider call and no real `claude` CLI, in tests or by hand. Every spawn in tests goes through `GuaranteedSpawnRunner` wrapping a stub `RuntimeProvider` that fails the test if it is touched where no spawn is expected. Read no key file or credential.
- **Public-repo cleanroom.** Tracked files and commit messages carry no personal machine paths, emails (the commit trailer's no-reply address is the only one), internal hostnames, private IPs or Claude web-app links. Invented fixtures only (`acme-org/atlas-service`, `worker@bureau.invalid`, `model-alpha-7`).
- **Layering.** `tests/test_layering.py` stays green and unedited: `src/bureau/rules/` is pure (no psycopg, subprocess, socket, http, mcp, fastapi); only `src/bureau/repositories/` imports psycopg or holds SQL.
- **Database.** Forward-only numbered migrations; never edit `0001`..`0005`. No SQL functions, triggers, procedures, views or `DO` blocks; `bigint generated always as identity` keys; no json/jsonb.
- **Never edit** `web/`, `.github/`, `docs/build-plan/`, `ops/`, `pyproject.toml`, `uv.lock`, `AGENTS.md`, `project-context.md`. No new dependency, MCP tool or REST route. No test is skipped, weakened or deleted beyond what this prompt names.
- **No delivery.** Commit on the run branch in the run worktree only. Never push; never open, ready or merge a pull request. The Conductor owns delivery and the Envoy merges.

## Do

1. New `worker/workflows/bureau_lite.py`: `BureauLiteDriver(store, spawn_runner, git, stage_root, host)` with `drive(run, project, heartbeat)`, `close_phase(run, project) -> bool`, `coverage_report(run, project) -> CoverageReport`. The constructor makes no store or git call (`tests/worker/test_sandbox_seams.py` builds `StepWorker` on a partial store).
2. Phases: `queued`, `coding`, `local_gates` (treated as `risk_scan`), `risk_scan`, `unit_review`, `phase_gates`, `phase_boundary`, `awaiting_adjudication`, `awaiting_boundary_adjudication`, `awaiting_merge_approval`. Any other phase raises `InvalidRequestError` before any spawn.
3. `queued`: before `host.setup_delivery`, `git.read_base_tip_file(... path=RISK_TAGS_PATH, max_bytes=MAX_RISK_TAGS_BYTES)` and `parse_risk_tags` (absent file means no tags). A refusal propagates and nothing else runs.
4. `risk_scan`: the authoritative tag read is `read_file_at(worktree, sha=run.base_sha, ...)`; `list_commits(base_sha, HEAD)`; `capture_commit_diff` and `scan_commit` for every commit without a row; `record_commit_scan`.
5. `unit_review`, only when `next_review_window` is not `None`: stage the window diff as `diff.patch` plus `task.md` (`host.cold_task_markdown`), `run_cold_diff_review(..., phase="unit_review")` routed with `resolve_role_model` (role `cold_reviewer`), save artifact `kind="diff"`, `name="unit.patch"` with the window SHAs, `record_verdict(review_mode="build_diff", artifact_version_id=..., git_head_sha=<window head>, diff_sha=...)`. BLOCKED bounces to `coding` with the findings as feedback while `mage` spawns are under `max_attempts = 1 + MAX_CODER_BOUNCES`, then `host.park_for_human_escalation`.
6. Coverage evidence: for each `build_diff` verdict with a `diff` artifact, `list_commits(artifact base, artifact head)`; a `GitOperationError` there means that verdict covers nothing.
7. `phase_gates`: `host.run_local_gates` at HEAD; failure bounces the same way. Dirty-tree results from the coder pass bounce as BRC does. On a resume in `coding` with prior coder spawns, rebuild the rework feedback with `host.latest_failure_feedback(run)` (prompt 03's delegate to BRC's `_latest_failure_feedback`: failing gate runs at `run.head_sha`, else the latest verdict's findings there).
8. `phase_boundary` = `close_phase`: fresh `list_commits`, `assert_phase_coverage`; on `GatePairingError` open a `genuine_fork` (`retry` / `cancel`, signals `(1,)`) with the fixed message through `host.open_checkpoint(..., status="awaiting_human", phase="awaiting_boundary_adjudication")` and return `False`. No `external_action` checkpoint.
   **Until prompt 05**, a passing boundary raises `InvalidRequestError("bureau-lite merge unlock pending")`, so no untested merge path exists. `awaiting_merge_approval` raises the same.
9. Forks: `awaiting_adjudication` calls `host.handle_adjudication_decision(run, project)` and `retry` resumes at `coding`. `awaiting_boundary_adjudication` calls it with `park_phase="awaiting_boundary_adjudication"` and `retry` resumes at `risk_scan` with no coder spawn first. Both set `max_attempts = prior mage spawns + 1 + MAX_CODER_BOUNCES`. The phase name is the only discriminator.
10. `runner.py`: construct the driver beside `PlanningDriver` and dispatch `bureau-lite` to it. The "scheduled for Milestone 3" refusal now covers only `bug-fix` and `code-review`.
11. `tests/worker/test_planning_producer_unit.py`: delete lines 1090-1100 exactly (two blank lines, the "scope guards" header, two blank lines, `test_bureau_lite_is_still_refused`); the file then ends at line 1089 plus its newline. Nothing else.
12. New `tests/worker/test_bureau_lite_unit.py` (stub store, git, host): window choice, bounce with findings in feedback, exhaustion parks at `awaiting_adjudication`, unknown phase refuses with no spawn, boundary refusal shape, `test_malformed_tags_refused_before_setup` (zero `setup_delivery` calls), `test_boundary_retry_resumes_at_risk_scan` (no coder spawn before the rescan; the open fork stays in its phase; budget reset), `test_exhaustion_retry_resumes_coding` (budget reset as BRC). Any `finish_spawn` fake in a test file this prompt creates or extends takes `actual_model: str | None = None` as a keyword after `usage` from the start: prompt 11 adds that keyword to `SpawnStore.finish_spawn`, and `GuaranteedSpawnRunner.execute` then always passes it.
13. New `tests/worker/test_bureau_lite_e2e.py` (Postgres 17, real git worktree, state seeded through the store, then `close_phase`): `test_unreviewed_flagged_commit_blocks_phase_closeout` (flagged commit with a scan and no passing verdict) and `test_unscanned_commit_blocks_phase_closeout`. Each ends `awaiting_human` / `awaiting_boundary_adjudication` with no `external_action` checkpoint. Prompt 05 adds the full-path tests here.
14. New `tests/worker/test_workflow_dispatch.py`: `bureau-lite` reaches its driver; `feature`, `execute-plan`, `build-review-cold` go where they did; `bug-fix` and `code-review` are still refused. Prompts 07 and 09 extend it. The same `finish_spawn` rule as step 12 applies to any fake here.
15. Append the three new modules to `PLANNING_TEST_MODULES`.

## Files you may touch

`src/bureau/worker/workflows/bureau_lite.py`, `src/bureau/worker/runner.py`, `tests/worker/test_bureau_lite_unit.py`, `tests/worker/test_bureau_lite_e2e.py`, `tests/worker/test_workflow_dispatch.py`, `tests/worker/test_planning_producer_unit.py` (that deletion only), `tests/test_no_live_provider.py` (module lines only).

Anything else: stop and report.

## Mutation checks (BR-6)

Apply each mutant alone to a clean tree, run the named test (must fail), revert, rerun (must pass). Record both runs in the handoff. Stage your finished work first; at the end `git diff --exit-code -- src` must exit 0, so no left-over mutant remains. No mutant is ever committed.

| Mutant | Change | Must go red |
|---|---|---|
| M10-a | `check_phase_coverage` stops reporting unscanned commits | `test_bureau_lite_e2e.py::test_unscanned_commit_blocks_phase_closeout` |
| M10-b | a BLOCKED verdict counts as passing | `test_bureau_lite_e2e.py::test_unreviewed_flagged_commit_blocks_phase_closeout` (seed the BLOCKED-only case) |

## Checkpoint (green before the next prompt)

Seams under test: `StepWorker.step_once` dispatch; `BureauLiteDriver.drive` and `close_phase` (checkpoints, run phase, spawn rows)

Load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify these seam tests before handoff (break the guarded behaviour, see red, restore, rerun green).

```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
BUREAU_TEST_ADMIN_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres uv run pytest tests/worker/test_bureau_lite_unit.py tests/worker/test_bureau_lite_e2e.py tests/worker/test_workflow_dispatch.py tests/worker/test_build_steps_seam.py tests/api/test_mcp_and_e2e_build_review_cold.py tests/worker/test_spawn_phase_build_review_cold.py tests/worker/test_planning_producer_unit.py tests/test_no_live_provider.py -v -rs
```

With a Postgres 17 server on that DSN (see `00-index.md`, or start one: `docker run -d --rm --name bureau3b-pg -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:5432:5432 postgres:17`): 0 failed, 0 errors, 0 skipped. Without a server and with `CI` unset, Postgres-backed tests skip with `Postgres 17 test server unavailable`; a skipped test is not a passed one. This prompt's mutation runs need those tests to execute: without a server, stop and report. Every test in `test_bureau_lite_e2e.py` needs the server. One pre-existing test (`test_bureau_lite_is_still_refused`) is gone.

Then `git add` your files and run the guard checks, which compare the tree with `14bbf42` (new files are seen only once added). Every command must exit 0.

```bash
git diff --exit-code 14bbf42 -- tests/api/test_mcp_and_e2e_build_review_cold.py tests/providers/test_spawn_accounting.py tests/test_layering.py tests/schema/test_schema_catalog.py tests/repositories/test_job_leases.py tests/rules/test_rules_unit.py tests/worker/test_spawn_phase_build_review_cold.py tests/worker/test_planning_e2e.py tests/worker/test_sandbox_seams.py tests/ops/test_run_report.py tests/api/test_validation_errors.py tests/api/test_interviews_mcp.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/services/test_interviews_service.py tests/services/test_intake_routing_unit.py tests/worker/test_intake_guard_unit.py
test -z "$(git diff -U0 14bbf42 -- tests/test_no_live_provider.py | command grep -E '^[+-]' | command grep -vE '^(\+\+\+|---) ' | command grep -vE '^\+    "tests/[a-z0-9_/]+\.py",$')"
git diff --exit-code 14bbf42 -- tests/worker/test_cold_stager.py tests/worker/test_conductor_unit.py tests/worker/test_cold_artifact_review.py
diff <(git diff -U0 14bbf42 -- tests/worker/test_planning_producer_unit.py | command grep -E '^[+-]' | command grep -vE '^(\+\+\+|---) ') <(git show 14bbf42:tests/worker/test_planning_producer_unit.py | sed -n '1090,1100p' | sed 's/^/-/')
git diff --exit-code 14bbf42 -- docs/spec.md
```

```bash
test -z "$(git diff 14bbf42 -- . ':(exclude)uv.lock' | command grep -nEi 'claude[.]ai|/[U]sers/|/home/[a-z]|@gmail\.|@[n]ovadiem|\b(10|192\.168|172\.(1[6-9]|2[0-9]|3[01]))\.[0-9]+\.[0-9]+')"
```

## Commit

Read the message against the cleanroom rule, then commit on the run branch. Subject: `Add bureau-lite driver up to the coverage boundary`. Last line:

```text
Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
```

(or your own model's trailer line). Do not push. Hand off with the commands run, their pass/skip counts, the mutation results and anything you did not verify.
