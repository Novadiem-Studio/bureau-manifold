# 02 — bureau-manifold: store surface and spawn phase key (issue #33)

Coder: The Systemsmith (model tier strong)
Execution-profile: role-default
Plan: `../05-planning-workflows-and-ast-preflight.md` §2 (workflows chunk, storage it needs). Analogs to mirror: `migrations/0004_probe_last_result_and_telemetry_indexes.sql` (add-column migration), `record_verdict` and `save_artifact` in `src/bureau/repositories/postgres.py` (transactional writes, run row lock).
Acceptance: AC-13; the store part of AC-7 and AC-8 (run-local).
Reviewability: `migrations/0005_spawn_phase.sql`, `src/bureau/models.py`, `src/bureau/providers/base.py`, `src/bureau/repositories/protocols.py` and `src/bureau/repositories/postgres.py`, two small edits each in `src/bureau/worker/runner.py` and `src/bureau/worker/stager.py`, one line in `tests/worker/test_cold_stager.py`, `docs/spec.md`, two new tests. Stop if any further guard file would need an edit.

Load `novadiem-engineering`, `AGENTS.md` (§ 2 layering, § 3 migrations), `project-context.md`. No live provider, no paid API, no push. Invented fixtures only.

## Do

1. New `migrations/0005_spawn_phase.sql` with a header comment in the style of 0004, then `alter table bureau.spawns add column phase text check (phase is null or phase ~ '^[a-z][a-z0-9_]{0,47}$');`. No new table, grant, function, trigger, view or `DO` block. Existing rows stay null.
2. `src/bureau/models.py`: add `phase: str | None = None` as the last field of `SpawnRecord`.
3. `src/bureau/providers/base.py`: add `phase: str | None = None` to `SpawnSpec`; add the `phase` keyword to `SpawnStore.start_spawn`; `GuaranteedSpawnRunner.execute` passes `phase=spec.phase`.
4. `src/bureau/repositories/protocols.py` and `src/bureau/repositories/postgres.py`:
   - `start_spawn(..., phase: str | None = None)` writes it. Every statement whose row goes to `_row_to_spawn` (in `start_spawn`, `finish_spawn`, `list_spawns`) returns `phase`, and `_row_to_spawn` reads it.
   - `replace_run_scope_paths(run_id: int, globs: Sequence[str]) -> list[str]`: one transaction, run row lock first (`_lock_run_phase_tx`), delete the run's `bureau.run_scope_paths` rows, insert the distinct globs, return them sorted.
   - `list_run_scope_paths(run_id: int) -> list[str]`: sorted.
   - `overrule_findings(verdict_id: int, reasons: Mapping[str, str]) -> list[FindingRecord]`: find the verdict's run, lock the run row, then set `status='overruled'` and `overrule_reason` only on that verdict's rows still `raised`; return the updated rows. A code that does not exist on that verdict raises `InvalidRequestError` and writes nothing.
5. `src/bureau/worker/runner.py`: `_run_coder_pass` sets `phase="coding"` on its `SpawnSpec`; `_run_cold_review_pass` passes `phase="cold_review"` to `run_cold_diff_review`.
6. `src/bureau/worker/stager.py`: give `run_cold_diff_review` an optional `phase: str | None = None` and pass it into its `SpawnSpec`. Change nothing else in this file.
7. `docs/spec.md` § 5 item 7: add `phase` to the `spawns` field list and mention migration 0005.
8. `tests/worker/test_cold_stager.py`: the only permitted guard edit. Add exactly the line `        phase: str | None = None,` (eight spaces) to the fake `start_spawn` keyword list. No assertion changes.
9. New `tests/repositories/test_planning_store.py`: `pytestmark = pytest.mark.postgres`, database reached only through the `store` / `migrated_db_urls` fixtures (never read the environment variable yourself). Cover: scope replace is a full replace and dedupes; `overrule_findings` changes only that verdict's `raised` rows and refuses an unknown code without writing; `start_spawn(phase=...)` round-trips; a spawn without a phase reads back `None`.
10. New `tests/worker/test_spawn_phase_build_review_cold.py` (same Postgres rules): a build-review-cold run's `mage` spawn reads back `phase='coding'` and its `cold_reviewer` spawn `phase='cold_review'`. Import `_ScriptedBuildAndColdReviewProvider` and `_init_bare_repo_with_seed_code` from `tests.api.test_mcp_and_e2e_build_review_cold`; do not edit that file.

Shared contract: `SpawnSpec.phase` is consumed by prompts 03, 04, 06 and 07; the three store methods by prompts 06 and 07.

## Checkpoint (green before 03)

Seams under test: `Store.start_spawn(phase=)`, `replace_run_scope_paths`, `list_run_scope_paths`, `overrule_findings`, and the phase recorded by a real build-review-cold run. Load `docs/conventions/tdd-seams.md` and mutation-verify (for example: drop the `raised` filter from `overrule_findings`).

```bash
uv run ruff check .
uv run mypy src ops tests
env -u BUREAU_TEST_ADMIN_DATABASE_URL -u CI uv run pytest -v -rs tests/schema tests/repositories tests/providers tests/worker/test_cold_stager.py tests/worker/test_spawn_phase_build_review_cold.py tests/api/test_mcp_and_e2e_build_review_cold.py
BUREAU_TEST_ADMIN_DATABASE_URL="${ADMIN_DSN:?set ADMIN_DSN, see AGENTS.md § 5}" uv run pytest -v -rs tests/schema tests/repositories tests/providers tests/worker/test_cold_stager.py tests/worker/test_spawn_phase_build_review_cold.py tests/api/test_mcp_and_e2e_build_review_cold.py
env -u BUREAU_TEST_ADMIN_DATABASE_URL -u CI uv run pytest -rs tests/api/test_interviews_mcp.py tests/worker/test_intake_guard_and_brief.py tests/worker/test_intake_guard_unit.py tests/services
BUREAU_TEST_ADMIN_DATABASE_URL="${ADMIN_DSN:?set ADMIN_DSN, see AGENTS.md § 5}" uv run pytest -rs tests/api/test_interviews_mcp.py tests/worker/test_intake_guard_and_brief.py tests/worker/test_intake_guard_unit.py tests/services
git diff --exit-code 390a945 -- tests/api/test_interviews_mcp.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/api/test_mcp_and_e2e_build_review_cold.py tests/services/test_interviews_service.py tests/services/test_intake_routing_unit.py tests/worker/test_intake_guard_unit.py tests/providers/test_spawn_accounting.py tests/test_layering.py tests/schema/test_schema_catalog.py tests/repositories/test_job_leases.py
test "$(git diff -U0 390a945 -- tests/worker/test_cold_stager.py | command grep -E '^[+-]' | command grep -vE '^(\+\+\+|---) ')" = "+        phase: str | None = None,"
```

`ADMIN_DSN` is the local admin DSN from `AGENTS.md` § 5. Without the variable: 0 failed, 0 errors, every skip reason is `Postgres 17 test server unavailable` (the two new modules skip, they do not fail). With it: 0 failed, 0 skipped. Both guard commands succeed; together these runs cover the FR-11 guard tests, which stay green and unedited.

## Commit

Commit this prompt's work on the worktree branch. Do not push and do not open a pull request.
