# 08 — bureau-manifold: `first_live_check` Postgres tests (pass, tampers, report, unknown slug)

Coder: The Systemsmith (model tier strong, `opus`)
Execution-profile: role-default
Plan: `../09-entrypoints-and-first-live-run.md` Phase 2 C3 (AC-16, AC-25 tests). Run spec: R-11, D-13, AC-16, AC-25, Edge cases (git failures). Analogs to mirror: the scripted drain helper added in prompt 05 (`tests/worker/test_worker_main.py`, AC-12 setup; import it, do not duplicate); `_ScriptedBuildAndColdReviewProvider` and `_init_bare_repo_with_seed_code` from `tests.api.test_mcp_and_e2e_build_review_cold` (import, never edit).
Reviewability: tests only, added to `tests/ops/test_first_live_check.py`; if a test shows `ops/first_live_check.py` is wrong, fix that file and nothing else. Stop instead of editing `runner.py`, `providers/` or `repositories/`.

## Do

All tests are `@pytest.mark.postgres` and run after an AC-12-style scripted drain into a local bare repo (the run is created through `control_plane.create_run`, the `run_create` path). Pass the DSN explicitly, because CI sets no `BUREAU_DATABASE_URL`: `environ={"BUREAU_DATABASE_URL": migrated_db_urls["service"]}`, `ps_reader=lambda: ""`, and `--remote-url` set to the bare repo path.

1. `test_passes_on_a_parked_scripted_run_and_fails_each_tampered_criterion` (AC-16): `main(["--run-slug", slug, "--remote-url", str(bare_repo)], ...)` prints seven `PASS` lines and returns 0. Then, each in turn and restored afterwards, expect return 1 and these fixed lines:
   - a spawn's `output_tokens` set to 0: `FAIL spawn_tokens: ...`;
   - a spawn reset to `started`: `FAIL no_started_spawns: ...`;
   - the bare repo's branch moved to a new commit the run worktree does not have: `FAIL verdict_head: pushed head differs` and `FAIL verdict_diff: diff unavailable`, no traceback;
   - `--remote-url` pointed at a path that does not exist: `FAIL verdict_head: remote unreadable` and `FAIL verdict_diff: no pushed head`, with no `git diff` call (wrap `ops.first_live_check.run_git` in a recording spy for this case);
   - a `worker_jobs` row set to `leased`: `FAIL no_leased_job: ...`;
   - an injected `ps` line for a worker (`python -m bureau.worker.main`): `FAIL no_leftover_process: ...`.
   For every case, stdout plus stderr contain none of: `str(bare_repo)`, the run's worktree path, `tmp_path`, the DSN or its password, and the word `Traceback`. Tampering writes through an owner-role connection from `migrated_db_urls`; the check itself stays on the read-only service session.
2. `test_report_flag_prints_six_sections` (AC-25): `main(["--run-slug", slug, "--report"], environ=..., ps_reader=lambda: "")` returns 0 and stdout contains, in order, exactly the six `## <section>` headers (`run`, `spawns`, `spawn_totals`, `verdicts`, `gate_runs`, `checkpoints`), each followed by a tab-separated header row equal to that section's column list from prompt 06, and no `PASS` or `FAIL` line.
3. `test_unknown_slug_fails_every_criterion` (AC-25): `--run-slug no-such-run` returns 1 and prints `FAIL run_state: run not found` then `FAIL <name>: no run` for the six other criteria; `ps_reader` is a spy that records zero calls, and no git call is made: `monkeypatch.setattr(ops.first_live_check, "run_git", <callable that fails the test>)` (the seam prompt 07 defines).
4. `test_report_for_unknown_slug` (AC-25): `--run-slug no-such-run --report` returns 1 with exactly `Run not found.` on stderr and nothing on stdout.
5. Cleanroom (AC-20): the only path-like values are `tmp_path` derivatives; no IP literals; no real remote URL.

## Checkpoint (green before 09)

Seams under test: `ops.first_live_check.main` (seven criteria against a real scripted run; fixed failure reasons; `--report` print path; unknown-slug behaviour; no leaked path, DSN or traceback). Load `docs/conventions/tdd-seams.md` and mutation-verify before handoff (for example: print `str(bare_repo)` in a failure reason, or let `verdict_head` pass when the pushed head differs, and confirm a test goes red).

```bash
uv run ruff check .
uv run mypy src ops tests
BUREAU_TEST_ADMIN_DATABASE_URL=<local-admin-dsn> uv run pytest -v tests/ops/
BUREAU_TEST_ADMIN_DATABASE_URL=<local-admin-dsn> uv run pytest -v
git diff --quiet main -- tests/api/test_mcp_and_e2e_build_review_cold.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/services/test_intake_routing_unit.py tests/api/test_auth_off_by_default.py tests/api/test_auth_gate.py tests/api/test_auth_config.py tests/test_layering.py tests/schema/test_schema_catalog.py && echo guards-unchanged
```

(If no local Postgres 17 admin DSN exists, these skip locally and CI must show them passing, not skipping.) Guard node ids in `00-index.md` "Guard tests" pass (AC-18, AC-19); diff adds only test code, plus any fix to `ops/first_live_check.py` the tests forced (AC-20).
