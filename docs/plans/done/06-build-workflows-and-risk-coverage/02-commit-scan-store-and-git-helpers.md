# 02 — bureau-manifold: commit scan storage (migration 0006) and git helpers (C1a-2)

Coder: The Systemsmith (model tier strong)
Execution-profile: role-default
Plan: `../06-build-workflows-and-risk-coverage.md` §2 C1; the run's `plan.md` Phase P1, C1a (split C1a-2); `spec.md` "Data model deltas", "System components"; requirements and decisions in the run's `spec.md` (`plan.md` and `spec.md` are handed to you with this prompt and are not in the repository). Analog to mirror: `migrations/0003_webhook_deliveries.sql` and `PostgresStore.record_gate_run`.
Reviewability: one new migration, `models.py`, the two `repositories/` files, `worker/git_ops.py`, two test files. Stop if an existing column or migration would have to change.

Load `novadiem-engineering`, `AGENTS.md` and `project-context.md`. Work from the root of the run's worktree (base `14bbf42`). Line numbers below are as of `14bbf42`; earlier prompts move them, so find the symbol.

## Context

Prompt 01 added `scan_commit`, `parse_risk_tags` and `rules/coverage.py`. Prompts 04 and 05 call the store methods and git helpers built here. Analogs: `migrations/0003_webhook_deliveries.sql` (insert-only table and grants), `PostgresStore.record_gate_run` (parent plus child rows in one transaction).

## Binding rules (no exceptions)

- **No paid or metered calls of any kind.** No OpenRouter call, key read or balance read. No ElevenLabs. No live provider call and no real `claude` CLI, in tests or by hand. Every spawn in tests goes through `GuaranteedSpawnRunner` wrapping a stub `RuntimeProvider` that fails the test if it is touched where no spawn is expected. Read no key file or credential.
- **Public-repo cleanroom.** Tracked files and commit messages carry no personal machine paths, emails (the commit trailer's no-reply address is the only one), internal hostnames, private IPs or Claude web-app links. Invented fixtures only (`acme-org/atlas-service`, `worker@bureau.invalid`, `model-alpha-7`).
- **Layering.** `tests/test_layering.py` stays green and unedited: `src/bureau/rules/` is pure (no psycopg, subprocess, socket, http, mcp, fastapi); only `src/bureau/repositories/` imports psycopg or holds SQL.
- **Database.** Forward-only numbered migrations; never edit `0001`..`0005`. No SQL functions, triggers, procedures, views or `DO` blocks; `bigint generated always as identity` keys; no json/jsonb.
- **Never edit** `web/`, `.github/`, `docs/build-plan/`, `ops/`, `pyproject.toml`, `uv.lock`, `AGENTS.md`, `project-context.md`. No new dependency, MCP tool or REST route. No test is skipped, weakened or deleted beyond what this prompt names.
- **No delivery.** Commit on the run branch in the run worktree only. Never push; never open, ready or merge a pull request. The Conductor owns delivery and the Envoy merges.

## Do

1. New `migrations/0006_commit_scans.sql` exactly as `spec.md` "Data model deltas": `bureau.commit_scans`, `bureau.commit_scan_surfaces`, `bureau.commit_scan_tags`, `select, insert` grants to `bureau_service`, `usage` on `bureau.commit_scans_id_seq`, header comment in the `0003` style. No update or delete grant.
2. `models.py`: `CommitScan(id, run_id, commit_sha, surfaces, risk_tags, scanned_at)` with `flagged`. (`RunTokenTotals` comes in prompt 12, not now.)
3. `repositories/protocols.py` and `postgres.py`: `record_commit_scan(*, run_id, commit_sha, surfaces, risk_tags) -> CommitScan` (one transaction; `on conflict (run_id, commit_sha) do nothing`; insert children only when the scan row is new; read back) and `list_commit_scans(run_id)` (ordered by id, surfaces and tags sorted).
4. `worker/git_ops.py`, all through the existing `_git` helper: `list_commits(worktree, *, base_sha, head_sha)`, `capture_commit_diff(worktree, commit_sha)` (first parent, `--no-renames`), `read_file_at(repo_path, *, sha, path, max_bytes)` (worktree or bare mirror; `None` when absent; oversize raises `InvalidRequestError`), `read_base_tip_file(*, github_repo, base_branch, path, max_bytes) -> tuple[str, str | None]` (mirror only, via `refs/remotes/origin/<base_branch>`).
5. `tests/repositories/test_commit_scan_store.py` (spec AC-3 on Postgres 17 through the `store` / `migrated_db_urls` fixtures: atomicity after a failed child write, idempotency, CHECK refusals, grants read from `information_schema.role_table_grants` as `tests/schema/test_schema_catalog.py` does).
6. `tests/worker/test_git_commit_ops.py` (scratch repos in `tmp_path`: listing order, merge commit diffed against first parent, rename yields both paths, `read_file_at` absent and oversize on a worktree and a bare clone, `read_base_tip_file` returns the new origin tip after the origin branch advances). Prompt 06 adds more cases to this file.
7. Append both new test modules to `PLANNING_TEST_MODULES`.

## Files you may touch

`migrations/0006_commit_scans.sql`, `src/bureau/models.py`, `src/bureau/repositories/protocols.py`, `src/bureau/repositories/postgres.py`, `src/bureau/worker/git_ops.py`, the two test files, `tests/test_no_live_provider.py` (module lines only).

Anything else: stop and report.

## Checkpoint (green before the next prompt)

Seams under test: `Store.record_commit_scan` / `list_commit_scans` against Postgres; the four `GitWorktreeManager` helpers against real git

Load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify these seam tests before handoff (break the guarded behaviour, see red, restore, rerun green).

```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
BUREAU_TEST_ADMIN_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres uv run pytest tests/repositories/test_commit_scan_store.py tests/worker/test_git_commit_ops.py tests/schema/test_schema_catalog.py tests/rules/test_risk_scan.py tests/rules/test_phase_coverage.py tests/rules/test_rules_unit.py tests/test_layering.py tests/test_no_live_provider.py -v -rs
```

With a Postgres 17 server on that DSN (see `00-index.md`, or start one: `docker run -d --rm --name bureau3b-pg -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:5432:5432 postgres:17`): 0 failed, 0 errors, 0 skipped. Without a server and with `CI` unset, Postgres-backed tests skip with `Postgres 17 test server unavailable`; a skipped test is not a passed one. Without one, report the exact pass and skip counts and say which tests did not run; the phase gate runs them. Only `test_commit_scan_store.py` and the schema catalog tests need the server; the git and rule tests run without it.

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

Read the message against the cleanroom rule, then commit on the run branch. Subject: `Add commit scan storage and git helpers`. Last line:

```text
Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
```

(or your own model's trailer line). Do not push. Hand off with the commands run, their pass/skip counts, the mutation results and anything you did not verify.
