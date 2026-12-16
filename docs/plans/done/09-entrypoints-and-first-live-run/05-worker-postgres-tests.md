# 05 — bureau-manifold: worker Postgres tests (empty queue, one job, SIGTERM)

Coder: The Systemsmith (model tier strong, `opus`)
Execution-profile: role-default
Plan: `../09-entrypoints-and-first-live-run.md` Phase 1 C2 (Postgres tests) and Integration gate P1. Run spec: R-7, R-8, AC-11, AC-12, AC-13, AC-13b, F-11, D-6, Edge cases (signal windows). Analogs to mirror: the real-`SIGTERM` subprocess test with a fake CLI in `tests/providers/test_spawn_accounting.py` (script written to `tmp_path`, `sys.path` insert of `src`, DSN passed in); fixtures `migrated_db_urls`, `store`, `pg_admin_dsn` in `tests/conftest.py`; `_ScriptedBuildAndColdReviewProvider` and `_init_bare_repo_with_seed_code` in `tests/api/test_mcp_and_e2e_build_review_cold.py` (import them, never edit that guard file).
Reviewability: tests only, added to `tests/worker/test_worker_main.py`; no production code expected. If a test shows `drain` or `main` is wrong, fix `src/bureau/worker/main.py` (prompt 04's file), and stop instead of touching `runner.py` or `providers/`. `@pytest.mark.postgres` tests may skip locally and must run on CI.

## Do

The AC-12, AC-13 and AC-13b tests create their run through `control_plane.create_run` (the `run_create` path; no interview) and use invented names (`acme-org/atlas-service`). The AC-11 test creates no run: its queue is empty by construction.

1. `test_main_on_an_empty_queue_exits_zero_and_claims_nothing` (AC-11, `@pytest.mark.postgres`): on a freshly migrated database with no project and no run, call `main(environ={"BUREAU_DATABASE_URL": migrated_db_urls["service"]}, drain_fn=recording_drain)`, where `recording_drain` records that it was called once and then delegates to the real `drain`. Over an empty queue `step_once` reaps, finds nothing and returns `False`, so `build_worker`'s `ClaudeCliProvider` and `GhCliDeliveryTransport` are constructed but never invoked. Prove that: `monkeypatch.setattr(subprocess, "Popen", <callable that fails the test>)` before calling `main`, so any `claude`, `git` or `gh` process (and so any network reach) fails the test. Assert: returns 0; `recording_drain` called once; `bureau.worker_jobs` and `bureau.spawns` stay empty.
2. `test_drain_processes_one_queued_job_exactly_once` (AC-12, postgres): one run drained with the scripted provider against a local bare repo (`StepWorker` built like the e2e guard test; `GitWorktreeManager(repo_url_resolver={repo: str(bare)})` and `LocalBareRepoDeliveryTransport`). `drain` returns 0; the run's single `worker_jobs` row has `status='done'` and `attempts=1`; zero rows `status='leased'`; zero spawns `status='started'`; the run is `awaiting_human` / `awaiting_merge_approval`. Factor the scripted-drain setup into a helper in this test module so prompt 08 can import it.
3. `test_sigterm_mid_spawn_leaves_no_started_spawn_and_no_lease` (AC-13, postgres): a subprocess runs `sys.exit(drain(worker))` over a `StepWorker` whose `ClaudeCliProvider(claude_bin=<fake cli>)` points at a fake CLI that writes its pid to a file and sleeps. Once a `started` spawn row and the pid file exist, the test sends real `SIGTERM` to the subprocess. Assert: exit code 143; no `started` spawn row and the last spawn is `terminated` with `ended_at` set; the run's `worker_jobs` row is `pending` with `leased_by` null; the fake CLI pid is gone within 2 s.
4. `test_sigterm_during_a_gate_leaves_no_started_spawn_and_no_lease` (AC-13b, postgres): same subprocess harness, scripted provider (the coder spawn completes at once), and a project whose single gate command is `echo $$ > <tmp>/gate.pid; exec sleep 60` (an absolute `tmp_path` literal, because the gate environment is scrubbed). Once the pid file exists, send `SIGTERM`. Assert: exit 143; the run has exactly one spawn, the `mage` spawn, `complete`, zero `started` rows and no `cold_reviewer` row; `os.killpg(gate_pid, 0)` raises `ProcessLookupError` within 2 s (gate process group gone, `src/bureau/worker/git_ops.py` `run_gate_command`); the `worker_jobs` row is `pending` with `leased_by` null. Assert the release outcome only: the reaper windows in the spec's Edge cases are not hit deterministically and are covered by the shipped `tests/repositories/test_job_leases.py::test_expired_lease_reaping_closes_orphaned_started_spawns`.
5. Subprocess scripts contain no personal paths: build every path from `tmp_path` and `Path(__file__)`. The subprocess DSN comes from `migrated_db_urls["service"]` only.

## Checkpoint (green before Integration gate P1)

Seams under test: `bureau.worker.main.drain` and `main` over a real Postgres queue (job completion exactly once; spawn and lease accounting under a real `SIGTERM`). Load `docs/conventions/tdd-seams.md` and mutation-verify before handoff (for example: remove `install_termination_signals` from `drain`, and confirm AC-13 and AC-13b go red).

```bash
uv run ruff check .
uv run mypy src ops tests
BUREAU_TEST_ADMIN_DATABASE_URL=<local-admin-dsn> uv run pytest -v tests/worker/test_worker_main.py
BUREAU_TEST_ADMIN_DATABASE_URL=<local-admin-dsn> uv run pytest -v
git diff --quiet main -- tests/api/test_mcp_and_e2e_build_review_cold.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/services/test_intake_routing_unit.py tests/api/test_auth_off_by_default.py tests/api/test_auth_gate.py tests/api/test_auth_config.py tests/test_layering.py tests/schema/test_schema_catalog.py && echo guards-unchanged
```

(`<local-admin-dsn>` is a local Postgres 17 admin DSN if the machine has one; otherwise the postgres tests skip locally and CI must show them passing, not skipping.) The guard node ids in `00-index.md` "Guard tests" pass; `guards-unchanged` prints (AC-18, AC-19).

Integration checkpoint P1 (Conductor): the commands above plus `git diff main --stat` listing only C1 and C2 files (prompts 01 to 05), the branch pushed, and CI green on the PR head with AC-11 to AC-13b passing and not skipped (AC-20).
