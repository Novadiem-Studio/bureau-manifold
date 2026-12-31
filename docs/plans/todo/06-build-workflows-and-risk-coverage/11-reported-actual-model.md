# 11 — bureau-manifold: record the model id the provider reports, issue #35 (C3b)

Coder: The Systemsmith (model tier strong)
Execution-profile: role-default
Plan: `../06-build-workflows-and-risk-coverage.md` §2 C3; the run's `plan.md` Phase P3, C3b; `spec.md` D-12, AC-17; requirements and decisions in the run's `spec.md` (`plan.md` and `spec.md` are handed to you with this prompt and are not in the repository). Analog to mirror: `parse_claude_json_envelope` and `PostgresStore.finish_spawn`.
Reviewability: `providers/claude_cli.py`, `providers/base.py`, two repository files, signature-only edits to the four existing fakes (plus, as a fallback only, to a stub this job created without the keyword), two new test files. Stop if any fake needs more than the `actual_model` keyword, or if a `finish_spawn` fake exists outside the nine files named in Do 4.

Load `novadiem-engineering`, `AGENTS.md` and `project-context.md`. Work from the root of the run's worktree (base `14bbf42`). Line numbers below are as of `14bbf42`; earlier prompts move them, so find the symbol.

## Context

`spawns.actual_model` holds the routed alias written at start. The CLI JSON envelope carries a top-level `modelUsage` object keyed by model id (`inputTokens`, `outputTokens`, `cacheReadInputTokens`, `cacheCreationInputTokens`). Tests use invented copies of that shape; no live CLI. `providers/base.py` already holds prompt 10's gate: keep it first in `execute`.

## Binding rules (no exceptions except Do 5)

- **No paid or metered calls of any kind.** No OpenRouter call, key read or balance read. No ElevenLabs. No live provider call and no real `claude` CLI, in tests or by hand. Every spawn in tests goes through `GuaranteedSpawnRunner` wrapping a stub `RuntimeProvider` that fails the test if it is touched where no spawn is expected, except Do 5's fake-CLI `invoke` cases, which run `ClaudeCliProvider` against a `tmp_path` script. Read no key file or credential.
- **Public-repo cleanroom.** Tracked files and commit messages carry no personal machine paths, emails (the commit trailer's no-reply address is the only one), internal hostnames, private IPs or Claude web-app links. Invented fixtures only (`acme-org/atlas-service`, `worker@bureau.invalid`, `model-alpha-7`).
- **Layering.** `tests/test_layering.py` stays green and unedited: `src/bureau/rules/` is pure (no psycopg, subprocess, socket, http, mcp, fastapi); only `src/bureau/repositories/` imports psycopg or holds SQL.
- **Database.** Forward-only numbered migrations; never edit `0001`..`0005`. No SQL functions, triggers, procedures, views or `DO` blocks; `bigint generated always as identity` keys; no json/jsonb.
- **Never edit** `web/`, `.github/`, `docs/build-plan/`, `ops/`, `pyproject.toml`, `uv.lock`, `AGENTS.md`, `project-context.md`. No new dependency, MCP tool or REST route. No test is skipped, weakened or deleted beyond what this prompt names.
- **No delivery.** Commit on the run branch in the run worktree only. Never push; never open, ready or merge a pull request. The Conductor owns delivery and the Envoy merges.

## Do

1. `providers/claude_cli.py`: `MODEL_ID_RE` (`^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,127}$`), `reported_model_from_envelope(stdout_text) -> str | None` (largest token sum wins, ties lexically smallest; anything missing or invalid gives `None`); `invoke` sets `reported_model` on complete and failed results; timeouts report none. `parse_claude_json_envelope` and `build_claude_argv` unchanged.
2. `providers/base.py`: `ProviderResult.reported_model: str | None = None`; `SpawnStore.finish_spawn` gains `actual_model: str | None = None`; `execute` passes the reported id on the normal path and `None` on exception paths.
3. `repositories/protocols.py` and `postgres.py`: `finish_spawn(..., actual_model=None)` with `set actual_model = coalesce(%s, actual_model)`; the already-closed branch unchanged.
4. Fake signature edits, nothing else in those files: `tests/worker/test_cold_stager.py` gains one line `        actual_model: str | None = None,` (eight spaces) after `usage`. In `test_conductor_unit.py`, `test_planning_producer_unit.py` and `test_cold_artifact_review.py`, replace the one-line parameter list with, each at eight spaces: `self,` / `spawn_id: int,` / `*,` / `status: SpawnStatus,` / `usage: TokenUsage | None = None,` / `actual_model: str | None = None,`.
   Prompts 03, 04, 05, 07, 08, 09 and 10 told every `finish_spawn` fake they wrote to take the keyword already, so the files they created normally need nothing. Run `git grep -n "def finish_spawn" -- tests` first. A fake in `tests/worker/test_build_steps_seam.py`, `tests/worker/test_bureau_lite_unit.py`, `tests/worker/test_workflow_dispatch.py`, `tests/worker/test_bug_fix_unit.py`, `tests/providers/test_third_party_gate.py` that lacks the keyword gets the same signature-only fix, nothing else: the multi-line parameter list with the `actual_model: str | None = None,` line after `usage`, as above (a one-line list with the keyword appended runs past ruff's 100-character limit). A `finish_spawn` fake in any other file: stop and report.
5. New `tests/providers/test_reported_model.py` (AC-17): parser cases with `model-alpha-7` / `model-beta-2`; `build_claude_argv` still passes the alias to `--model`; three `invoke` cases with `ClaudeCliProvider(claude_bin=str(fake_cli))`, `fake_cli` a `tmp_path` script starting `#!{sys.executable}` that prints the invented envelope and exits (the pattern in `tests/providers/test_spawn_accounting.py`; do not import from it), `spec.cwd=tmp_path`, no `oauth_token_file`. This is the one named exception to stub providers. No real `claude` binary is ever resolved.
6. New `tests/repositories/test_spawn_actual_model.py` (Postgres 17, through `GuaranteedSpawnRunner` with a stub provider): alias `opus` plus reported `model-alpha-7` reads `model-alpha-7` with `configured_model` unchanged; none reported keeps `opus`; a failed spawn that reported an id records it.
7. Append only `tests/repositories/test_spawn_actual_model.py` to `PLANNING_TEST_MODULES`. **Never append `test_reported_model.py`**: it imports `bureau.providers.claude_cli` by design and the guard would fail.

## Files you may touch

`src/bureau/providers/claude_cli.py`, `src/bureau/providers/base.py`, `src/bureau/repositories/protocols.py`, `src/bureau/repositories/postgres.py`, the four fake files (signature only), as a fallback only `tests/worker/test_build_steps_seam.py`, `tests/worker/test_bureau_lite_unit.py`, `tests/worker/test_workflow_dispatch.py`, `tests/worker/test_bug_fix_unit.py`, `tests/providers/test_third_party_gate.py` (the `actual_model` keyword only, per Do 4), the two new test files, `tests/test_no_live_provider.py` (module lines only).

Anything else: stop and report.

## Checkpoint (green before the next prompt)

Seams under test: `ClaudeCliProvider.invoke` (fake CLI script); `spawns.actual_model` after `GuaranteedSpawnRunner.execute`

Load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify these seam tests before handoff (break the guarded behaviour, see red, restore, rerun green).

```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
BUREAU_TEST_ADMIN_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres uv run pytest tests/providers/test_reported_model.py tests/repositories/test_spawn_actual_model.py tests/providers/test_spawn_accounting.py tests/providers/test_claude_argv_modes.py tests/providers/test_third_party_gate.py tests/worker/test_cold_stager.py tests/worker/test_conductor_unit.py tests/worker/test_cold_artifact_review.py tests/worker/test_planning_producer_unit.py tests/worker/test_sandbox_seams.py tests/worker/test_build_steps_seam.py tests/worker/test_bureau_lite_unit.py tests/worker/test_workflow_dispatch.py tests/worker/test_bug_fix_unit.py tests/test_no_live_provider.py -v -rs
```

With a Postgres 17 server on that DSN (see `00-index.md`, or start one: `docker run -d --rm --name bureau3b-pg -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:5432:5432 postgres:17`): 0 failed, 0 errors, 0 skipped. Without a server and with `CI` unset, Postgres-backed tests skip with `Postgres 17 test server unavailable`; a skipped test is not a passed one. Without one, report the exact pass and skip counts and say which tests did not run; the phase gate runs them. `test_spawn_actual_model.py` needs the server.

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

The last two checks cover the fallback fakes. They compare the staged tree with `HEAD` (prompt 10's commit), so run them after `git add` and before you commit. The first fails on a `finish_spawn` fake outside the nine known files; the second passes when those five files are untouched (the normal case) or carry only the `actual_model` keyword, and fails on any other change.

```bash
test -z "$(git grep -l 'def finish_spawn' -- tests | command grep -vxF -e tests/worker/test_cold_stager.py -e tests/worker/test_conductor_unit.py -e tests/worker/test_planning_producer_unit.py -e tests/worker/test_cold_artifact_review.py -e tests/worker/test_build_steps_seam.py -e tests/worker/test_bureau_lite_unit.py -e tests/worker/test_workflow_dispatch.py -e tests/worker/test_bug_fix_unit.py -e tests/providers/test_third_party_gate.py)"
norm_fake() { sed -E 's/,? *actual_model: str \| None = None,?//' | tr -d ' \t\n' | sed 's/,)/)/g'; }; bad_fake=0; for f in tests/worker/test_build_steps_seam.py tests/worker/test_bureau_lite_unit.py tests/worker/test_workflow_dispatch.py tests/worker/test_bug_fix_unit.py tests/providers/test_third_party_gate.py; do test "$(git show "HEAD:$f" | norm_fake)" = "$(git show ":$f" | norm_fake)" || { echo "more than the actual_model keyword: $f"; bad_fake=1; }; done; test "$bad_fake" = 0
```

```bash
test -z "$(git diff 14bbf42 -- . ':(exclude)uv.lock' | command grep -nEi 'claude[.]ai|/[U]sers/|/home/[a-z]|@gmail\.|@[n]ovadiem|\b(10|192\.168|172\.(1[6-9]|2[0-9]|3[01]))\.[0-9]+\.[0-9]+')"
```

## Commit

Read the message against the cleanroom rule, then commit on the run branch. Subject: `Record the provider-reported model id (#35)`. Last line:

```text
Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
```

(or your own model's trailer line). Do not push. Hand off with the commands run, their pass/skip counts, the mutation results and anything you did not verify.
