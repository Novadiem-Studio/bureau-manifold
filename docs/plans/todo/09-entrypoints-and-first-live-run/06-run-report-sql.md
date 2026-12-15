# 06 — bureau-manifold: `ops/run_report.sql` and its read-only test

Coder: The Systemsmith (model tier strong, `opus`)
Execution-profile: role-default
Plan: `../09-entrypoints-and-first-live-run.md` Phase 2 C3 (report SQL). Run spec: R-10, D-12, Data models, AC-14, Report gaps. Analogs to mirror: `ops/bootstrap_roles.sql` (a plain SQL file under `ops/`); fixtures `migrated_db_urls`, `store` in `tests/conftest.py`; seeding through `PostgresStore` methods as in `tests/providers/test_spawn_accounting.py`.
Reviewability: new `ops/run_report.sql`, new `tests/ops/test_run_report.py`; no migration, no view, no generated files. Column names come from `migrations/0001_initial.sql`; if a needed column does not exist, stop and report it (the gaps list in the spec is how that is recorded), do not add a migration.

## Do

1. Create `ops/run_report.sql`: six `select` statements, one per section, each filtered by `current_setting('bureau_report.run_id')::bigint` (an unset setting errors rather than returning another run). A header comment gives both invocations: `PGOPTIONS='-c bureau_report.run_id=<id> -c default_transaction_read_only=on' psql ... -f ops/run_report.sql`, and `python -m ops.first_live_check --run-slug <slug> --report`. Read-only: no insert, update, delete, DDL or `set_config` inside the file. Sections and exact column lists, in order (D-12):
   1. `run`: `run_id, slug, workflow, status, phase, created_at, closed_at, elapsed`
   2. `spawns`: `spawn_id, role, host, configured_model, actual_model, override_reason, attempt_no, is_rework, status, turns, input_tokens, cache_create_tokens, cache_read_tokens, output_tokens, advisor_tokens, started_at, ended_at, wall_time`
   3. `spawn_totals`: `role, spawns, turns, input_tokens, cache_create_tokens, cache_read_tokens, output_tokens, advisor_tokens, wall_time`
   4. `verdicts`: `verdict_id, review_mode, decision, spawn_id, git_head_sha, diff_sha, blockers, warnings, findings_open`
   5. `gate_runs`: `gate_run_id, gate_name, mode, head_sha, exit_code, duration_ms, outcome_tag, created_at`
   6. `checkpoints`: `checkpoint_id, seq_no, kind, status, raised_at, resolved_at, parked, decided_source, decision_text`
   `elapsed` and `parked` use `coalesce(end, now()) - start`; `blockers` and `warnings` count findings by severity; `findings_open` counts findings with `status='raised'`. `outcome_tag` is reported even though nothing writes it today (gap 6).
2. Create `tests/ops/test_run_report.py` with `test_report_returns_six_sections_for_one_run_only` (AC-14, `@pytest.mark.postgres`): seed two runs through `PostgresStore` methods (invented names). Run A gets two spawns with their five token counts and a non-null wall time, one verdict with `blockers=1` and `warnings=1`, one gate run with its `duration_ms` and a null `outcome_tag`, and one decided checkpoint. Execute the whole file in a session opened with `default_transaction_read_only=on` after `select set_config('bureau_report.run_id', %s, false)` for run A, walking `cursor.nextset()`. Assert six result sets whose column names equal the lists above, run A's values (`parked` equals `resolved_at - raised_at`, `decided_source` present), and no run B row. The read-only session proves the file writes nothing. Keep the "execute the file and walk the sets" helper test-local in this file. Prompt 07 defines `ops.first_live_check.run_report(conn, run_id)` with the same recipe and prompt 08 covers it through `--report`; this test file is not edited after this prompt.

## Checkpoint (green before 07)

Seams under test: `ops/run_report.sql` as an executable contract (six result sets, exact columns, single-run filter, read-only). Load `docs/conventions/tdd-seams.md` and mutation-verify before handoff (for example: drop the run filter from one section, or rename a column, and confirm the test goes red).

```bash
uv run ruff check .
uv run mypy src ops tests
BUREAU_TEST_ADMIN_DATABASE_URL=<local-admin-dsn> uv run pytest -v tests/ops/test_run_report.py
uv run pytest -v
git diff --quiet main -- tests/api/test_mcp_and_e2e_build_review_cold.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/services/test_intake_routing_unit.py tests/api/test_auth_off_by_default.py tests/api/test_auth_gate.py tests/api/test_auth_config.py tests/test_layering.py tests/schema/test_schema_catalog.py && echo guards-unchanged
```

Guard node ids in `00-index.md` "Guard tests" pass (AC-18, AC-19); diff adds only the two new files; `tests/schema/test_schema_catalog.py` stays green because no schema object is added (AC-20).
