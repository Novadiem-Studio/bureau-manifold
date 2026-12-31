# 06 — bureau-manifold: `run_create` review targets and mirror diff capture (C2a)

Coder: The Systemsmith (model tier strong)
Execution-profile: role-default
Plan: `../06-build-workflows-and-risk-coverage.md` §2 C2; the run's `plan.md` Phase P2, C2a; `spec.md` D-8, AC-11 (git part), AC-12; requirements and decisions in the run's `spec.md` (`plan.md` and `spec.md` are handed to you with this prompt and are not in the repository). Analog to mirror: the `issue_number` path through `create_run`, and `create_readonly_checkout`.
Reviewability: service, REST, MCP and store signatures plus one git helper, one new test file and cases in another. Stop if a new route, tool or column would be needed.

Load `novadiem-engineering`, `AGENTS.md` and `project-context.md`. Work from the root of the run's worktree (base `14bbf42`). Line numbers below are as of `14bbf42`; earlier prompts move them, so find the symbol.

## Context

`code-review` (prompt 07) needs a target. It is stored in the existing `runs.branch` / `runs.pr_number`, meaning the reviewed target for that workflow only. `test_git_commit_ops.py` exists from prompt 02. Analogs: the `issue_number` path through `create_run`; `GitWorktreeManager.create_readonly_checkout` (mirror-only git).

## Binding rules (no exceptions)

- **No paid or metered calls of any kind.** No OpenRouter call, key read or balance read. No ElevenLabs. No live provider call and no real `claude` CLI, in tests or by hand. Every spawn in tests goes through `GuaranteedSpawnRunner` wrapping a stub `RuntimeProvider` that fails the test if it is touched where no spawn is expected. Read no key file or credential.
- **Public-repo cleanroom.** Tracked files and commit messages carry no personal machine paths, emails (the commit trailer's no-reply address is the only one), internal hostnames, private IPs or Claude web-app links. Invented fixtures only (`acme-org/atlas-service`, `worker@bureau.invalid`, `model-alpha-7`).
- **Layering.** `tests/test_layering.py` stays green and unedited: `src/bureau/rules/` is pure (no psycopg, subprocess, socket, http, mcp, fastapi); only `src/bureau/repositories/` imports psycopg or holds SQL.
- **Database.** Forward-only numbered migrations; never edit `0001`..`0005`. No SQL functions, triggers, procedures, views or `DO` blocks; `bigint generated always as identity` keys; no json/jsonb.
- **Never edit** `web/`, `.github/`, `docs/build-plan/`, `ops/`, `pyproject.toml`, `uv.lock`, `AGENTS.md`, `project-context.md`. No new dependency, MCP tool or REST route. No test is skipped, weakened or deleted beyond what this prompt names.
- **No delivery.** Commit on the run branch in the run worktree only. Never push; never open, ready or merge a pull request. The Conductor owns delivery and the Envoy merges.

## Do

1. `Store.create_run` and `PostgresStore.create_run`: optional `branch: str | None = None`, `pr_number: int | None = None`, written to the existing columns.
2. `services/control_plane.py`: `create_run` takes `target_branch`, `target_pr_number`. `code-review` requires exactly one; every other workflow refuses both; branch must match `^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$` with no `..`. Every refusal is `InvalidRequestError` with fixed text, no caller value echoed. `update_run`: beside the existing `shift_workflow` value check, refuse with `InvalidRequestError("shift_workflow does not apply to code-review")` when the run's workflow or the value is `code-review`.
3. `api/app.py`: a `_NewRunBody` base with today's fields; `RunCreateBody(_NewRunBody)` adds `target_branch: str | None` (`max_length=200`) and `target_pr_number: int | None` (`ge=1`); `InterviewStartBody(_NewRunBody)`; `post_run` passes both.
4. `api/mcp_server/tools.py`: `RunCreateArgs` adds both fields; the `run_create` input schema is `_NEW_RUN_PROPERTIES` plus the two (`interview_start` keeps `_NEW_RUN_PROPERTIES` alone); the description gains one clause naming them for `code-review` and saying `branch` / `pr_number` then name the reviewed target, which the run never merges. `server.py` passes both. `guide.py`: the `run_create(...)` signature line gains `target_branch=None, target_pr_number=None`. `INSTRUCTIONS` stays within 2,000 characters.
5. `worker/git_ops.py`: `capture_target_diff(*, github_repo, base_branch, target_branch, target_pr_number) -> DiffSnapshot`, in the bare mirror only, every ref fully qualified: base `refs/remotes/origin/<base>`, branch target `refs/remotes/origin/<target_branch>`, PR target fetched `+refs/pull/<n>/head:refs/bureau/pr/<n>`; then merge base and `git diff --binary` by SHA. Never resolve a bare branch name: the clone keeps stale `refs/heads/*` copies. A missing ref raises `GitOperationError`.
6. New `tests/api/test_run_create_targets.py` (AC-12, Postgres 17, MCP and REST): rule refusals are MCP `invalid_request` / REST 400; shape refusals REST 422; every body checked for no echoed value as `tests/api/test_validation_errors.py` does; `interview_start` schemas unchanged; `run_update` `shift_workflow` into and out of `code-review` refused on both surfaces with no command row appended.
7. `tests/worker/test_git_commit_ops.py`, add: worktrees root untouched; mirror `refs/heads/*` unchanged; a PR ref survives a second `ensure_mirror`; stale-ref case (mirror created, then the origin target branch advances; the capture returns the new origin tip).
8. Append `tests/api/test_run_create_targets.py` to `PLANNING_TEST_MODULES`.

## Files you may touch

`src/bureau/repositories/protocols.py`, `src/bureau/repositories/postgres.py`, `src/bureau/services/control_plane.py`, `src/bureau/api/app.py`, `src/bureau/api/mcp_server/tools.py`, `src/bureau/api/mcp_server/server.py`, `src/bureau/api/mcp_server/guide.py` (signature line only), `src/bureau/worker/git_ops.py`, the two test files, `tests/test_no_live_provider.py` (module lines only).

Anything else: stop and report.

## Checkpoint (green before the next prompt)

Seams under test: `run_create` / `run_update` over MCP and REST; `capture_target_diff` against real git

Load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify these seam tests before handoff (break the guarded behaviour, see red, restore, rerun green).

```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
BUREAU_TEST_ADMIN_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres uv run pytest tests/api/test_run_create_targets.py tests/worker/test_git_commit_ops.py tests/api/test_validation_errors.py tests/api/test_interviews_mcp.py tests/services/test_intake_routing_unit.py tests/services/test_interviews_service.py tests/test_no_live_provider.py -v -rs
```

With a Postgres 17 server on that DSN (see `00-index.md`, or start one: `docker run -d --rm --name bureau3b-pg -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:5432:5432 postgres:17`): 0 failed, 0 errors, 0 skipped. Without a server and with `CI` unset, Postgres-backed tests skip with `Postgres 17 test server unavailable`; a skipped test is not a passed one. Without one, report the exact pass and skip counts and say which tests did not run; the phase gate runs them. The API tests and `tests/services/test_interviews_service.py` need the server; the git tests run without it. The two services tests pass unedited: they are the proof the `create_run` / `update_run` edits changed nothing for other workflows.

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

Read the message against the cleanroom rule, then commit on the run branch. Subject: `Accept code-review targets and capture their diff`. Last line:

```text
Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
```

(or your own model's trailer line). Do not push. Hand off with the commands run, their pass/skip counts, the mutation results and anything you did not verify.
