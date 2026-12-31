# 05 — bureau-manifold: `bureau-lite` merge unlock, `FR-7` sentence, e2e and campaign `AC-10` mutation runs (C1c)

Coder: The Systemsmith (model tier strong)
Execution-profile: role-default
Plan: `../06-build-workflows-and-risk-coverage.md` §2 C1; the run's `plan.md` Phase P1, C1c and Integration gate P1; `spec.md` D-13, AC-6, AC-7, AC-8, AC-20; requirements and decisions in the run's `spec.md` (`plan.md` and `spec.md` are handed to you with this prompt and are not in the repository). Analog to mirror: `tests/api/test_mcp_and_e2e_build_review_cold.py` and `StepWorker._handle_merge_decision`.
Reviewability: `rules/pairing.py` (verbatim move), a small addition in `bureau_lite.py`, one line of `docs/spec.md`, tests. Stop if a second line of `docs/spec.md` or any `build-review-cold` behaviour would change.

Load `novadiem-engineering`, `AGENTS.md` and `project-context.md`. Work from the root of the run's worktree (base `14bbf42`). Line numbers below are as of `14bbf42`; earlier prompts move them, so find the symbol.

## Context

`BureauLiteDriver` (prompt 04) stops at the coverage boundary and raises "bureau-lite merge unlock pending". For `bureau-lite` only, the coverage check replaces the verdict at HEAD (checkpoint 01, D-13): merge needs the coverage re-check on fresh git state plus every required gate green at HEAD. Accepted cost: the merged tree is not always the reviewed tree. `BuildHost.handle_merge_decision` takes `terminal_check`.

## Binding rules (no exceptions)

- **No paid or metered calls of any kind.** No OpenRouter call, key read or balance read. No ElevenLabs. No live provider call and no real `claude` CLI, in tests or by hand. Every spawn in tests goes through `GuaranteedSpawnRunner` wrapping a stub `RuntimeProvider` that fails the test if it is touched where no spawn is expected. Read no key file or credential.
- **Public-repo cleanroom.** Tracked files and commit messages carry no personal machine paths, emails (the commit trailer's no-reply address is the only one), internal hostnames, private IPs or Claude web-app links. Invented fixtures only (`acme-org/atlas-service`, `worker@bureau.invalid`, `model-alpha-7`).
- **Layering.** `tests/test_layering.py` stays green and unedited: `src/bureau/rules/` is pure (no psycopg, subprocess, socket, http, mcp, fastapi); only `src/bureau/repositories/` imports psycopg or holds SQL.
- **Database.** Forward-only numbered migrations; never edit `0001`..`0005`. No SQL functions, triggers, procedures, views or `DO` blocks; `bigint generated always as identity` keys; no json/jsonb.
- **Never edit** `web/`, `.github/`, `docs/build-plan/`, `ops/`, `pyproject.toml`, `uv.lock`, `AGENTS.md`, `project-context.md`. No new dependency, MCP tool or REST route. No test is skipped, weakened or deleted beyond what this prompt names.
- **No delivery.** Commit on the run branch in the run worktree only. Never push; never open, ready or merge a pull request. The Conductor owns delivery and the Envoy merges.

## Do

1. A passing boundary calls `host.open_merge_checkpoint` (replace the pending refusal). It binds the latest `diff.patch`, saved by the coder pass at the post-coder HEAD. No full `base..HEAD` cold review runs.
2. `rules/pairing.py`: move the gate half of `verify_terminal_pairing` (lines 27-44: the SHA length check and the required/any gate checks) verbatim into `verify_gates_at_head(*, head_sha, required_gate_names, gate_runs) -> None`, and call it first from `verify_terminal_pairing`. Same checks, same messages; the verdict half unchanged. Update the module docstring.
3. `awaiting_merge_approval` calls `host.handle_merge_decision(..., terminal_check=...)`. The driver's terminal check first re-runs the coverage assertion on fresh git state (raise `GatePairingError`, no fork here), then `verify_gates_at_head` with `run.head_sha`, the project gate names and the HEAD gate runs. It never calls `verify_terminal_pairing` and never reads verdicts at HEAD. With no project gates, the required list is empty and the any-green rule applies, as today.
4. `docs/spec.md`: edit line 57 (`FR-7`) in place. Replace only its second sentence; no reflow. The exact expected line is the single-quoted string in the `test` command under the guard checks below. Copy from there, not from the indented block in `spec.md` D-13.
5. `test_bureau_lite_unit.py`: add `test_terminal_check_requires_gates_at_head` (a missing or red required gate at HEAD raises `GatePairingError`) and `test_terminal_check_needs_no_verdict_at_head` (full coverage, green gates, no verdicts: returns). Any `finish_spawn` fake in a test file this prompt creates or extends takes `actual_model: str | None = None` as a keyword after `usage` from the start: prompt 11 adds that keyword to `SpawnStore.finish_spawn`, and `GuaranteedSpawnRunner.execute` then always passes it.
6. `test_bureau_lite_e2e.py`: full-path tests through `StepWorker.step_once`, a scripted provider and a local bare origin (copy the pattern of `tests/api/test_mcp_and_e2e_build_review_cold.py`; do not import from it). Seed origin `main` with the AC-6 `project-context.md`. Add, with the counts spec AC-6 states per scenario: `test_only_flagged_window_is_cold_reviewed` (a), `test_base_project_context_tag_flags_commit` (b, which also deletes the `json risk_tags` block in the same commit), `test_blocked_window_rereviews_same_base` (c), `test_boundary_retry_rescans_and_passes` (AC-7 (c); also cover `cancel` closing the run `cancelled`), `test_merge_rechecks_coverage` (AC-8, shape below; `merge_pr` never called, run fails), `test_happy_path_merges_once` (`merge_pr` once, `merge_method="merge"`, zero `conductor` spawns). Every scenario asserts zero `cold_reviewer` spawns outside phase `unit_review`, a `commit_scans` row for every commit in `base..HEAD`, and a parked `external_action` checkpoint. Every scripted path and line except the `migrations/` file is proven unflagged in the module (`assert classify_risk_surfaces(paths, text) == ()`).
7. `test_merge_rechecks_coverage` fixture shape. The window must cover the flagged commit and end before HEAD, so HEAD needs a commit after the flagged one:
   - one coder pass makes two commits: `F` adds `migrations/0002_atlas.sql` (flagged, S1), then `U` adds `docs/notes.md` (unflagged). HEAD is `U`. Let `S` be the setup's `[skip ci]` start commit, the parent of `F`;
   - drive with `step_once` to the parked `external_action` checkpoint: one `unit_review`, APPROVED, over the window `(S, U]`;
   - with HEAD still `U`, seed through the store a `diff` artifact `name="unit.patch"` with `git_base_sha=S`, `git_head_sha=F` (not `diff.patch`, so the checkpoint's bound artifact and the HEAD-drift guard stay silent), then `record_verdict(review_mode="build_diff", decision="BLOCKED", artifact_version_id=<that artifact>, git_head_sha=F)` with `spawn_id` = the run's existing `unit_review` `cold_reviewer` spawn (no new spawn row, so the zero-`cold_reviewer`-outside-`unit_review` assertion still holds). Its id is newer than the APPROVED one, so it is the latest verdict covering `F` (D-4) and `F` is unreviewed. Gate runs at `U` stay green;
   - approve the checkpoint through the store; the next `step_once` raises `GatePairingError` from the coverage re-check, the run ends `failed`, `merge_pr` has zero calls.

## Files you may touch

`src/bureau/worker/workflows/bureau_lite.py`, `src/bureau/rules/pairing.py`, `docs/spec.md` (line 57 only), `tests/worker/test_bureau_lite_unit.py`, `tests/worker/test_bureau_lite_e2e.py`.

Anything else: stop and report.

## Mutation checks (BR-6)

Apply each mutant alone to a clean tree, run the named test (must fail), revert, rerun (must pass). Record both runs in the handoff. Stage your finished work first; at the end `git diff --exit-code -- src` must exit 0, so no left-over mutant remains. No mutant is ever committed.

| Mutant | Change | Must go red |
|---|---|---|
| M10-a | `check_phase_coverage` stops reporting unscanned commits | `test_phase_coverage.py::test_unscanned_commit_reported`, `test_bureau_lite_e2e.py::test_unscanned_commit_blocks_phase_closeout` |
| M10-b | a BLOCKED or raised-blocker verdict counts as passing | `test_phase_coverage.py::test_blocked_verdict_does_not_cover`, `::test_unreviewed_flagged_commit_blocks_phase_closeout` |
| M10-c | the driver computes the review window as `None` | `::test_blocked_window_rereviews_same_base`, `::test_base_project_context_tag_flags_commit` |
| M10-d | `scan_commit` ignores project tags | `test_risk_scan.py::test_tag_only_commit_is_flagged`, `::test_base_project_context_tag_flags_commit` |
| M10-e | the verdict range excludes its head commit | `test_phase_coverage.py::test_range_includes_head_commit` |
| M10-f | the merge decision skips the coverage re-check | `::test_merge_rechecks_coverage` |
| M10-g | `risk_scan` passes `tags=()` to `scan_commit` | `::test_base_project_context_tag_flags_commit` |
| M10-h | the terminal check skips `verify_gates_at_head` | `test_bureau_lite_unit.py::test_terminal_check_requires_gates_at_head` |

## Checkpoint (green before the next prompt)

Seams under test: `StepWorker.step_once` end to end for `bureau-lite` (merge call, spawn rows, scan rows); `verify_gates_at_head`

Load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify these seam tests before handoff (break the guarded behaviour, see red, restore, rerun green).

```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
BUREAU_TEST_ADMIN_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres uv run pytest tests/worker/test_bureau_lite_e2e.py tests/worker/test_bureau_lite_unit.py tests/worker/test_workflow_dispatch.py tests/worker/test_build_steps_seam.py tests/rules/test_rules_unit.py tests/api/test_mcp_and_e2e_build_review_cold.py tests/worker/test_spawn_phase_build_review_cold.py tests/test_no_live_provider.py -v -rs
```

With a Postgres 17 server on that DSN (see `00-index.md`, or start one: `docker run -d --rm --name bureau3b-pg -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:5432:5432 postgres:17`): 0 failed, 0 errors, 0 skipped. Without a server and with `CI` unset, Postgres-backed tests skip with `Postgres 17 test server unavailable`; a skipped test is not a passed one. This prompt's mutation runs need those tests to execute: without a server, stop and report. `tests/rules/test_rules_unit.py` passes unedited.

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

Read the message against the cleanroom rule, then commit on the run branch. Subject: `Unlock bureau-lite merge on coverage plus gates`. Last line:

```text
Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
```

(or your own model's trailer line). Do not push. Hand off with the commands run, their pass/skip counts, the mutation results and anything you did not verify.

## Integration gate P1 (checkpoint 03)

This prompt closes Phase P1. After the commit, run the whole gate. The Conductor then pushes the phase to the PR head and requires CI green there; you do not push.

```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
BUREAU_TEST_ADMIN_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres uv run pytest tests/rules/test_risk_scan.py tests/rules/test_phase_coverage.py tests/repositories/test_commit_scan_store.py tests/worker/test_git_commit_ops.py tests/worker/test_build_steps_seam.py tests/worker/test_bureau_lite_unit.py tests/worker/test_bureau_lite_e2e.py tests/worker/test_workflow_dispatch.py -v -rs
BUREAU_TEST_ADMIN_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres uv run pytest -v -rs
```

Full suite expected: 0 failed, 0 errors, 0 skipped, 1 deselected (the `live` test). For scale, at `14bbf42` the suite reads 1297 passed, 0 skipped, 1 deselected with a server, and 1181 passed, 116 skipped, 1 deselected without one.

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
docs/spec.md'
extra="$(git diff --name-only 14bbf42 -- . ':(exclude)docs/plans/todo/06-build-workflows-and-risk-coverage' | command grep -vxF -e "$allowed")"
test -z "$extra" || { echo "out of scope: $extra"; false; }
```

The scope check leaves out this prompt folder, which the Conductor commits as the build's input.
