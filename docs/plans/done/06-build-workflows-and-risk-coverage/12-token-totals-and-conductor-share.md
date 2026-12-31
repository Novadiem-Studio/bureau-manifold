# 12 — bureau-manifold: run token totals and the Conductor share regression (C3c)

Coder: The Systemsmith (model tier strong)
Execution-profile: role-default
Plan: `../06-build-workflows-and-risk-coverage.md` §2 C3; the run's `plan.md` Phase P3, C3c and Integration gate P3; `spec.md` D-11, AC-15, AC-16, AC-18; requirements and decisions in the run's `spec.md` (`plan.md` and `spec.md` are handed to you with this prompt and are not in the repository). Analog to mirror: `PostgresStore.get_ops_snapshot` and `tests/worker/test_planning_e2e.py`.
Reviewability: new `rules/accounting.py`, one model, one repository query, two test files. Stop if an API field, `ops/run_report.sql` or a planning-driver change seems needed.

Load `novadiem-engineering`, `AGENTS.md` and `project-context.md`. Work from the root of the run's worktree (base `14bbf42`). Line numbers below are as of `14bbf42`; earlier prompts move them, so find the symbol.

## Context

Conductor spawns use role `conductor`; build workflows spawn none, so the regression drives a planning run. Spawn rows carry five token columns. Analogs: `PostgresStore.get_ops_snapshot` (aggregate into a frozen model), `tests/worker/test_planning_e2e.py`.

## Binding rules (no exceptions)

- **No paid or metered calls of any kind.** No OpenRouter call, key read or balance read. No ElevenLabs. No live provider call and no real `claude` CLI, in tests or by hand. Every spawn in tests goes through `GuaranteedSpawnRunner` wrapping a stub `RuntimeProvider` that fails the test if it is touched where no spawn is expected. Read no key file or credential.
- **Public-repo cleanroom.** Tracked files and commit messages carry no personal machine paths, emails (the commit trailer's no-reply address is the only one), internal hostnames, private IPs or Claude web-app links. Invented fixtures only (`acme-org/atlas-service`, `worker@bureau.invalid`, `model-alpha-7`).
- **Layering.** `tests/test_layering.py` stays green and unedited: `src/bureau/rules/` is pure (no psycopg, subprocess, socket, http, mcp, fastapi); only `src/bureau/repositories/` imports psycopg or holds SQL.
- **Database.** Forward-only numbered migrations; never edit `0001`..`0005`. No SQL functions, triggers, procedures, views or `DO` blocks; `bigint generated always as identity` keys; no json/jsonb.
- **Never edit** `web/`, `.github/`, `docs/build-plan/`, `ops/`, `pyproject.toml`, `uv.lock`, `AGENTS.md`, `project-context.md`. No new dependency, MCP tool or REST route. No test is skipped, weakened or deleted beyond what this prompt names.
- **No delivery.** Commit on the run branch in the run worktree only. Never push; never open, ready or merge a pull request. The Conductor owns delivery and the Envoy merges.

## Do

1. New `rules/accounting.py`: `CONDUCTOR_ROLE`, `CONDUCTOR_SHARE_LIMIT = 0.10`, `CONDUCTOR_SHARE_TARGET = 0.05`, `conductor_share(totals) -> float | None` (`None` for a zero total). `models.py`: `RunTokenTotals(conductor_tokens, total_tokens)`.
2. `Store.get_run_token_totals(run_id)` and the Postgres query: one select over `bureau.spawns`, sum of input, cache_create, cache_read, output and advisor tokens, each `coalesce(..., 0)`, any status, Conductor part by `sum(...) filter (where role = 'conductor')`; no rows gives `(0, 0)`.
3. New `tests/repositories/test_token_totals.py` (AC-15, including `test_totals_match_python_sum`, nulls, two runs, an empty run, `conductor_share` cases).
4. New `tests/worker/test_conductor_token_share.py::test_execute_plan_conductor_share_below_ten_percent` (AC-16): an `execute-plan` run through `StepWorker` on Postgres 17 with a self-contained scripted provider modelled on `test_planning_e2e.py` (copy, do not import), usage per role from D-11, one BLOCKED `spec_plan` verdict adjudicated `fix`, `design_model` approved through the checkpoint decision service. Assert Conductor spawns = 2 (one `triage`, one `adjudicate`), query equals the Python sum over `list_spawns`, share `< 0.10` and `< 0.05`. The docstring states that the count assertion is structural, and that the ratio depends on the fixture sizes and is not a measurement of real-world share.
5. Append both test modules to `PLANNING_TEST_MODULES`.

## Files you may touch

`src/bureau/rules/accounting.py`, `src/bureau/models.py`, `src/bureau/repositories/protocols.py`, `src/bureau/repositories/postgres.py`, the two test files, `tests/test_no_live_provider.py` (module lines only).

Anything else: stop and report.

## Mutation checks (BR-6)

Apply each mutant alone to a clean tree, run the named test (must fail), revert, rerun (must pass). Record both runs in the handoff. Stage your finished work first; at the end `git diff --exit-code -- src` must exit 0, so no left-over mutant remains. No mutant is ever committed.

| Mutant | Change | Must go red |
|---|---|---|
| M11-f | the planning driver adjudicates every verdict, approvals included | the share test (count assertion) |
| M11-g | the totals query drops `cache_read_tokens` | `test_totals_match_python_sum` |
| M11-h | the Conductor filter becomes `role <> 'conductor'` | the share test (share assertion red, count assertion still green) and `test_totals_match_python_sum` |

M11-f edits `workflows/planning.py` temporarily only; it is not a file you may change.

## Checkpoint (green before the next prompt)

Seams under test: `Store.get_run_token_totals` against Postgres; the share over rows a real `execute-plan` run wrote

Load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify these seam tests before handoff (break the guarded behaviour, see red, restore, rerun green).

```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
BUREAU_TEST_ADMIN_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres uv run pytest tests/repositories/test_token_totals.py tests/worker/test_conductor_token_share.py tests/worker/test_planning_e2e.py tests/test_layering.py tests/test_no_live_provider.py -v -rs
```

With a Postgres 17 server on that DSN (see `00-index.md`, or start one: `docker run -d --rm --name bureau3b-pg -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:5432:5432 postgres:17`): 0 failed, 0 errors, 0 skipped. Without a server and with `CI` unset, Postgres-backed tests skip with `Postgres 17 test server unavailable`; a skipped test is not a passed one. This prompt's mutation runs need those tests to execute: without a server, stop and report. The share test and the Postgres totals tests need the server.

Then `git add` your files and run the guard checks, which compare the tree with `14bbf42` (new files are seen only once added). Every command must exit 0.

```bash
git diff --exit-code 14bbf42 -- tests/api/test_mcp_and_e2e_build_review_cold.py tests/providers/test_spawn_accounting.py tests/test_layering.py tests/schema/test_schema_catalog.py tests/repositories/test_job_leases.py tests/rules/test_rules_unit.py tests/worker/test_spawn_phase_build_review_cold.py tests/worker/test_planning_e2e.py tests/worker/test_sandbox_seams.py tests/ops/test_run_report.py tests/api/test_validation_errors.py tests/api/test_interviews_mcp.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/services/test_interviews_service.py tests/services/test_intake_routing_unit.py tests/worker/test_intake_guard_unit.py
test -z "$(git diff -U0 14bbf42 -- tests/test_no_live_provider.py | command grep -E '^[+-]' | command grep -vE '^(\+\+\+|---) ' | command grep -vE '^\+    "tests/[a-z0-9_/]+\.py",$')"
test "$(git diff -U0 14bbf42 -- tests/worker/test_cold_stager.py | command grep -E '^[+-]' | command grep -vE '^(\+\+\+|---) ')" = "+        actual_model: str | None = None,"
test -z "$(git diff -U0 14bbf42 -- tests/worker/test_conductor_unit.py tests/worker/test_cold_artifact_review.py | command grep -E '^[+-]' | command grep -vE '^(\+\+\+|---) ' | command grep -vE '^-        self, spawn_id: int, \*, status: SpawnStatus, usage: TokenUsage \| None = None$|^\+        (self,|spawn_id: int,|\*,|status: SpawnStatus,|usage: TokenUsage \| None = None,|actual_model: str \| None = None,)$')"
diff <(git diff -U0 14bbf42 -- tests/worker/test_planning_producer_unit.py | command grep -E '^[+-]' | command grep -vE '^(\+\+\+|---) ' | command grep -vE '^-        self, spawn_id: int, \*, status: SpawnStatus, usage: TokenUsage \| None = None$|^\+        (self,|spawn_id: int,|\*,|status: SpawnStatus,|usage: TokenUsage \| None = None,|actual_model: str \| None = None,)$') <(git show 14bbf42:tests/worker/test_planning_producer_unit.py | sed -n '1090,1100p' | sed 's/^/-/')
diff <(git show 14bbf42:docs/spec.md | sed '57d') <(sed '57d' docs/spec.md)
test "$(sed -n 57p docs/spec.md)" = '- **FR-7 (Committed-Repo Integration Gate & SHA Pairing):** `integration.py` resolves test/lint/typecheck gates from `base_sha` + `project_gates`, never from coder claims. Unlocking merge requires `gate_runs.head_sha == verdicts.git_head_sha == branch HEAD` with both green, except in `bureau-lite`, where green gates at branch HEAD plus a passing phase-boundary coverage check (every commit since `base_sha` scanned, every risk-flagged commit covered by a passing cold verdict) replace the verdict at HEAD; the accepted cost is that the merged tree is not always the reviewed tree.'
```

```bash
test -z "$(git diff 14bbf42 -- . ':(exclude)uv.lock' | command grep -nEi 'claude[.]ai|/[U]sers/|/home/[a-z]|@gmail\.|@[n]ovadiem|\b(10|192\.168|172\.(1[6-9]|2[0-9]|3[01]))\.[0-9]+\.[0-9]+')"
```

## Commit

Read the message against the cleanroom rule, then commit on the run branch. Subject: `Add run token totals and Conductor share regression`. Last line:

```text
Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
```

(or your own model's trailer line). Do not push. Hand off with the commands run, their pass/skip counts, the mutation results and anything you did not verify.

## Integration gate P3 (checkpoint 05)

This prompt closes Phase P3 and the build. After the commit, run the whole gate. The Conductor then pushes to the PR head and requires CI green there; you do not push.

```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
BUREAU_TEST_ADMIN_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres uv run pytest tests/providers/test_third_party_gate.py tests/worker/test_third_party_policy_pg.py tests/providers/test_reported_model.py tests/repositories/test_spawn_actual_model.py tests/repositories/test_token_totals.py tests/worker/test_conductor_token_share.py -v -rs
BUREAU_TEST_ADMIN_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres uv run pytest -v -rs
```

Then the scrubbed-`PATH` run (AC-18). It fails before pytest if `claude` still resolves, and calls the project interpreter because `uv` is not on that `PATH`. If `git` is not under `/usr/bin` or `/bin`, stop and report; do not widen `PATH` to a directory holding `claude`.

```bash
env -u CI BUREAU_TEST_ADMIN_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres PATH=/usr/bin:/bin /bin/sh -c 'if command -v claude >/dev/null 2>&1; then echo "claude resolves on the scrubbed PATH" >&2; exit 1; fi; exec .venv/bin/python -m pytest -q -rs'
```

Both full runs expected: 0 failed, 0 errors, 0 skipped, 1 deselected.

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
tests/worker/test_bug_fix_e2e.py
src/bureau/rules/routing.py
src/bureau/rules/accounting.py
src/bureau/providers/base.py
src/bureau/providers/claude_cli.py
tests/providers/test_third_party_gate.py
tests/worker/test_third_party_policy_pg.py
tests/providers/test_reported_model.py
tests/repositories/test_spawn_actual_model.py
tests/repositories/test_token_totals.py
tests/worker/test_conductor_token_share.py
tests/worker/test_cold_stager.py
tests/worker/test_conductor_unit.py
tests/worker/test_cold_artifact_review.py'
extra="$(git diff --name-only 14bbf42 -- . ':(exclude)docs/plans/todo/06-build-workflows-and-risk-coverage' | command grep -vxF -e "$allowed")"
test -z "$extra" || { echo "out of scope: $extra"; false; }
```

The scope check leaves out this prompt folder, which the Conductor commits as the build's input.
