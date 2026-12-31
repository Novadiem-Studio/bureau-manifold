# 10 — bureau-manifold: hard `allow_third_party_review` gate in the spawn runner (C3a)

Coder: The Systemsmith (model tier strong)
Execution-profile: role-default
Plan: `../06-build-workflows-and-risk-coverage.md` §2 C3; the run's `plan.md` Phase P3, C3a; `spec.md` D-10, AC-13, AC-14; requirements and decisions in the run's `spec.md` (`plan.md` and `spec.md` are handed to you with this prompt and are not in the repository). Analog to mirror: `resolve_role_model` in `rules/routing.py`.
Reviewability: `rules/routing.py`, `providers/base.py`, a small wiring in `runner.py`, two test files. Stop if a `SpawnSpec` field, a stager signature, a router or an OpenRouter provider seems needed: none is.

Load `novadiem-engineering`, `AGENTS.md` and `project-context.md`. Work from the root of the run's worktree (base `14bbf42`). Line numbers below are as of `14bbf42`; earlier prompts move them, so find the symbol.

## Context

Every spawn passes `GuaranteedSpawnRunner.execute` (`providers/base.py`). `projects.allow_third_party_review` is stored and defaults `false`, but nothing reads it. `claude` and `openai` are subscription hosts (checkpoint 01); only metered hosts need the flag. Prompt 11 also edits `providers/base.py`.

## Binding rules (no exceptions)

- **No paid or metered calls of any kind.** No OpenRouter call, key read or balance read. No ElevenLabs. No live provider call and no real `claude` CLI, in tests or by hand. Every spawn in tests goes through `GuaranteedSpawnRunner` wrapping a stub `RuntimeProvider` that fails the test if it is touched where no spawn is expected. Read no key file or credential.
- **Public-repo cleanroom.** Tracked files and commit messages carry no personal machine paths, emails (the commit trailer's no-reply address is the only one), internal hostnames, private IPs or Claude web-app links. Invented fixtures only (`acme-org/atlas-service`, `worker@bureau.invalid`, `model-alpha-7`).
- **Layering.** `tests/test_layering.py` stays green and unedited: `src/bureau/rules/` is pure (no psycopg, subprocess, socket, http, mcp, fastapi); only `src/bureau/repositories/` imports psycopg or holds SQL.
- **Database.** Forward-only numbered migrations; never edit `0001`..`0005`. No SQL functions, triggers, procedures, views or `DO` blocks; `bigint generated always as identity` keys; no json/jsonb.
- **Never edit** `web/`, `.github/`, `docs/build-plan/`, `ops/`, `pyproject.toml`, `uv.lock`, `AGENTS.md`, `project-context.md`. No new dependency, MCP tool or REST route. No test is skipped, weakened or deleted beyond what this prompt names.
- **No delivery.** Commit on the run branch in the run worktree only. Never push; never open, ready or merge a pull request. The Conductor owns delivery and the Envoy merges.

## Do

1. `rules/routing.py`: `SUBSCRIPTION_HOSTS = frozenset({"claude", "openai"})` and `assert_host_permitted(host, *, allow_third_party_review)` raising `InvalidRequestError("third-party host requires allow_third_party_review")`.
2. `providers/base.py`: `ThirdPartyPolicy = Callable[[int], bool]`; `GuaranteedSpawnRunner(store, provider, *, third_party_policy=None)`. First statements of `execute`, before `start_spawn`: when `spec.host not in SUBSCRIPTION_HOSTS`, `allow = policy(spec.run_id) if policy else False`, then `assert_host_permitted`. Unwired denies. Two-argument constructions keep working.
3. `worker/runner.py`: `project_third_party_policy(store)` (run, then project, then flag; a missing run or project returns `False`; read per non-subscription spawn); `StepWorker` passes it to its runner. No store call in the constructor.
4. New `tests/providers/test_third_party_gate.py` (AC-13): a recording store counting `start_spawn`; a provider fake whose `invoke` calls `pytest.fail`; `monkeypatch` replaces `socket.socket.connect` and `subprocess.Popen` with failing functions. Cases: `test_openrouter_refused_before_any_spawn_or_network`, `test_unwired_runner_denies`, allowed policy (fake provider called once, spawn closed), claude never consults the policy, `test_openai_never_consults_policy`. Do not import `bureau.providers.claude_cli`. Any `finish_spawn` fake in a test file this prompt creates or extends takes `actual_model: str | None = None` as a keyword after `usage` from the start: prompt 11 adds that keyword to `SpawnStore.finish_spawn`, and `GuaranteedSpawnRunner.execute` then always passes it.
5. New `tests/worker/test_third_party_policy_pg.py` (AC-14, Postgres 17): `test_stored_flag_false_refuses_and_writes_no_spawn`; the flip to `true` through `upsert_project` reaches the fake provider and writes one closed row; an unknown run id denies.
6. Append both test modules to `PLANNING_TEST_MODULES`.

## Files you may touch

`src/bureau/rules/routing.py`, `src/bureau/providers/base.py`, `src/bureau/worker/runner.py`, the two test files, `tests/test_no_live_provider.py` (module lines only).

Anything else: stop and report.

## Mutation checks (BR-6)

Apply each mutant alone to a clean tree, run the named test (must fail), revert, rerun (must pass). Record both runs in the handoff. Stage your finished work first; at the end `git diff --exit-code -- src` must exit 0, so no left-over mutant remains. No mutant is ever committed.

| Mutant | Change | Must go red |
|---|---|---|
| M11-a | `execute` no longer calls `assert_host_permitted` | `test_openrouter_refused_before_any_spawn_or_network` |
| M11-b | the gate moves after `start_spawn` | same test (zero `start_spawn` calls) and `test_stored_flag_false_refuses_and_writes_no_spawn` |
| M11-c | an unwired policy defaults to allow | `test_unwired_runner_denies` |
| M11-d | `project_third_party_policy` returns `True` regardless | `test_stored_flag_false_refuses_and_writes_no_spawn` |
| M11-e | `SUBSCRIPTION_HOSTS` gains `"openrouter"` | `test_openrouter_refused_before_any_spawn_or_network` |

## Checkpoint (green before the next prompt)

Seams under test: `GuaranteedSpawnRunner.execute` refusal (no spawn row, no network); `project_third_party_policy` against the stored flag

Load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify these seam tests before handoff (break the guarded behaviour, see red, restore, rerun green).

```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
BUREAU_TEST_ADMIN_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres uv run pytest tests/providers/test_third_party_gate.py tests/worker/test_third_party_policy_pg.py tests/providers/test_spawn_accounting.py tests/worker/test_sandbox_seams.py tests/test_layering.py tests/test_no_live_provider.py -v -rs
```

With a Postgres 17 server on that DSN (see `00-index.md`, or start one: `docker run -d --rm --name bureau3b-pg -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:5432:5432 postgres:17`): 0 failed, 0 errors, 0 skipped. Without a server and with `CI` unset, Postgres-backed tests skip with `Postgres 17 test server unavailable`; a skipped test is not a passed one. This prompt's mutation runs need those tests to execute: without a server, stop and report. `test_third_party_policy_pg.py` needs the server. `test_spawn_accounting.py` passes unedited.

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

Read the message against the cleanroom rule, then commit on the run branch. Subject: `Refuse metered review hosts unless the project allows them`. Last line:

```text
Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
```

(or your own model's trailer line). Do not push. Hand off with the commands run, their pass/skip counts, the mutation results and anything you did not verify.
