# 08 — bureau-manifold: `bug-fix` rules and repro stage (C2c)

Coder: The Systemsmith (model tier strong)
Execution-profile: role-default
Plan: `../06-build-workflows-and-risk-coverage.md` §2 C2; the run's `plan.md` Phase P2, C2c; `spec.md` "System components" (`rules/bug_fix.py`), D-7, AC-9; requirements and decisions in the run's `spec.md` (`plan.md` and `spec.md` are handed to you with this prompt and are not in the repository). Analog to mirror: `rules/planning.py` and `PlanningDriver._analysis`.
Reviewability: new `rules/bug_fix.py`, new `worker/workflows/bug_fix.py` (repro stage only), two test files. No dispatch change. Stop before any coder spawn: that is prompt 09.

Load `novadiem-engineering`, `AGENTS.md` and `project-context.md`. Work from the root of the run's worktree (base `14bbf42`). Line numbers below are as of `14bbf42`; earlier prompts move them, so find the symbol.

## Context

`BuildHost` exists (`workflows/build_steps.py`). `host.setup_delivery` leaves the run in phase `coding`, so this driver must move it to `repro` itself. Analogs: `rules/planning.py` (reply schema, parser, prompt builder), `PlanningDriver._analysis` (read-only producer spawn, bounded rework).

## Binding rules (no exceptions)

- **No paid or metered calls of any kind.** No OpenRouter call, key read or balance read. No ElevenLabs. No live provider call and no real `claude` CLI, in tests or by hand. Every spawn in tests goes through `GuaranteedSpawnRunner` wrapping a stub `RuntimeProvider` that fails the test if it is touched where no spawn is expected. Read no key file or credential.
- **Public-repo cleanroom.** Tracked files and commit messages carry no personal machine paths, emails (the commit trailer's no-reply address is the only one), internal hostnames, private IPs or Claude web-app links. Invented fixtures only (`acme-org/atlas-service`, `worker@bureau.invalid`, `model-alpha-7`).
- **Layering.** `tests/test_layering.py` stays green and unedited: `src/bureau/rules/` is pure (no psycopg, subprocess, socket, http, mcp, fastapi); only `src/bureau/repositories/` imports psycopg or holds SQL.
- **Database.** Forward-only numbered migrations; never edit `0001`..`0005`. No SQL functions, triggers, procedures, views or `DO` blocks; `bigint generated always as identity` keys; no json/jsonb.
- **Never edit** `web/`, `.github/`, `docs/build-plan/`, `ops/`, `pyproject.toml`, `uv.lock`, `AGENTS.md`, `project-context.md`. No new dependency, MCP tool or REST route. No test is skipped, weakened or deleted beyond what this prompt names.
- **No delivery.** Commit on the run branch in the run worktree only. Never push; never open, ready or merge a pull request. The Conductor owns delivery and the Envoy merges.

## Do

1. New `rules/bug_fix.py`, exactly the names in `spec.md`: `REPRO_GATE_NAME`, `REPRO_JSON_SCHEMA`, `ReproSpec`, `parse_repro_reply` (`ProducerOutputError`; NUL refused), `render_repro_md` / `parse_repro_md` (exact round trip), `build_repro_prompt`, `NOT_RED_LOG_MARKERS`, `repro_refusal_reason`, `is_red`, `RED_GREEN_LOG_TAIL`, `compose_red_green_md` (byte-exact content per D-7, fence one backtick longer than the longest run inside, minimum three), `coder_repro_context`.
2. New `worker/workflows/bug_fix.py`: `BugFixDriver(store, spawn_runner, git, sandbox, stage_root, host)` with `drive`. Constructor makes no store or git call. Phases here: `queued`, `repro`, `awaiting_repro_adjudication`; unknown phase raises `InvalidRequestError` with no spawn.
3. `queued`: `host.setup_delivery`, then phase `repro`. `repro`: Analizer spawn (`role="analizer"`, `read_only=True`, `isolated=False`, `json_schema=REPRO_JSON_SCHEMA`, `phase="repro"`, cwd = run worktree), routed by `resolve_role_model`; then require `is_worktree_clean` and unchanged HEAD, else `BureauError`; save `kind="repro"`, `name="repro.md"`, `created_by_spawn_id`; run the command only through `sandbox.run_gate` at the starting HEAD; `record_gate_run(gate_name="repro", head_sha=<start>)`; the same clean-and-HEAD check again, else `BureauError`.
4. `repro_refusal_reason` not `None`: rework the Analizer with the reason, exit code and last 500 log characters; two bounces; then a `genuine_fork` (`retry` / `cancel`) through `host.open_checkpoint(..., phase="awaiting_repro_adjudication")`. That phase calls `host.handle_adjudication_decision(run, project, park_phase="awaiting_repro_adjudication")`; `retry` resumes at `repro` with budget = prior `analizer` spawns in phase `repro` + 1 + 2, and rebuilds the rework text from the latest `repro` gate run (ignore the handler's feedback). A malformed reply gets the same bounded rework.
5. Red: set phase `coding`. **Until prompt 09**, reaching `coding` raises `InvalidRequestError("bug-fix fix stage pending")`. No dispatch yet.
6. `tests/rules/test_bug_fix_rules.py`: parser accept and reject, round trip; `is_red` / `repro_refusal_reason` cases exactly as AC-9 lists (exit 1 with an assertion log is red; 0, 124, 126, 127, 137 and -9 are not, with their fixed reasons; exits 1 to 5 with each marker are not); `compose_red_green_md` byte-exact for one invented pair, including a log holding a triple-backtick run.
7. `tests/worker/test_bug_fix_unit.py` (stub store, git, sandbox, host): spawn flags; red path; exit 0, 124 and 127 bounce; missing test file (exit 4 with pytest's `file or directory not found:` line) bounces; exhaustion parks at `awaiting_repro_adjudication` and stays there while open; `retry` resumes at `repro` with a fresh budget; dirty worktree after the Analizer fails; dirty worktree or moved HEAD after the red run fails; zero `mage` spawns. Any `finish_spawn` fake in a test file this prompt creates or extends takes `actual_model: str | None = None` as a keyword after `usage` from the start: prompt 11 adds that keyword to `SpawnStore.finish_spawn`, and `GuaranteedSpawnRunner.execute` then always passes it.
8. Append both test modules to `PLANNING_TEST_MODULES`.

## Files you may touch

`src/bureau/rules/bug_fix.py`, `src/bureau/worker/workflows/bug_fix.py`, `tests/rules/test_bug_fix_rules.py`, `tests/worker/test_bug_fix_unit.py`, `tests/test_no_live_provider.py` (module lines only).

Anything else: stop and report.

## Checkpoint (green before the next prompt)

Seams under test: `repro_refusal_reason`, `compose_red_green_md`, `parse_repro_reply`; `BugFixDriver.drive` repro stage

Load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify these seam tests before handoff (break the guarded behaviour, see red, restore, rerun green).

```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
uv run pytest tests/rules/test_bug_fix_rules.py tests/worker/test_bug_fix_unit.py tests/test_layering.py tests/test_no_live_provider.py -v
```

Expected: 0 failed, 0 errors, 0 skipped (stubs only, no database).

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

Read the message against the cleanroom rule, then commit on the run branch. Subject: `Add bug-fix repro rules and stage`. Last line:

```text
Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
```

(or your own model's trailer line). Do not push. Hand off with the commands run, their pass/skip counts, the mutation results and anything you did not verify.
