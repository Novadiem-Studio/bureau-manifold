# 04 — bureau-manifold: drain-and-exit worker `bureau.worker.main`

Coder: The Systemsmith (model tier strong, `opus`)
Execution-profile: role-default
Plan: `../09-entrypoints-and-first-live-run.md` Phase 1 C2. Run spec: System components (`src/bureau/worker/main.py`), D-6..D-9, Drift F-5 and F-6, R-6, R-7, AC-7, AC-8, AC-9, AC-10, AC-24 (worker half). Analogs to mirror: `StepWorker(...)` construction in `tests/api/test_mcp_and_e2e_build_review_cold.py` (read only); `install_termination_signals` and `SignalTerminatedError` in `src/bureau/providers/base.py`; `ops/migrate.py:main` for exit codes.
Reviewability: new `src/bureau/worker/main.py` and new `tests/worker/test_worker_main.py` (unit tests plus one subprocess wiring smoke in this prompt); no generated files. Stop instead of editing `src/bureau/worker/runner.py` or anything under `src/bureau/providers/`; if a stop hook is needed, report it (spec "Out of scope").

## Do

1. Create `src/bureau/worker/main.py` (contract):
   - `WORKER_DIR_NAME = "bureau-manifold-worker"`; define its own `DB_URL_REFUSED_MESSAGE = "Refused: BUREAU_DATABASE_URL is not set."` and `STORE_FAILED_MESSAGE = "Could not open the database ({name})."`; do not import `bureau.api.main` (it would load FastAPI into the worker process).
   - `SupportsStepOnce`: a local `Protocol` with `step_once() -> bool`.
   - `drain(worker: SupportsStepOnce) -> int`: runs `while worker.step_once(): pass` inside `with install_termination_signals():`. Returns 0 when drained; `128 + signum` on `SignalTerminatedError` (143 for `SIGTERM`, 130 for `SIGINT`); 1 on any `Exception` after printing `Worker stopped: <ClassName>.` to stderr (class name only, never the message). No further `step_once` after a signal. The previous `SIGTERM`/`SIGINT` handlers are restored after `drain` (that is what the shipped context manager does; the test asserts it).
   - `build_worker(store: Store) -> StepWorker`: `worker_id=f"drain-{os.getpid()}"`, `ClaudeCliProvider()` (host `claude` login, D-9), `GitWorktreeManager(mirrors_root=<tempfile.gettempdir()>/bureau-manifold-worker/mirrors, worktrees_root=<tempfile.gettempdir()>/bureau-manifold-worker/worktrees)` (both roots required, no defaults, `src/bureau/worker/git_ops.py`), `GhCliDeliveryTransport()`, other arguments at their defaults. Add the D-8 comment: `shortcut: temp-dir mirrors and worktrees can be cleaned by the OS after days, move to a configured volume in 4b.`
   - `main(argv: list[str] | None = None, environ: Mapping[str, str] | None = None, *, store_factory: Callable[[str], Store] = _default_store_factory, drain_fn: Callable[[SupportsStepOnce], int] = drain) -> int`, with `_default_store_factory(dsn)` returning `PostgresStore(dsn, min_size=1, max_size=4)`. Refuse (stderr `DB_URL_REFUSED_MESSAGE`, return 2) when `BUREAU_DATABASE_URL` is unset or blank; call `store_factory(dsn)` inside `try`/`except Exception` (stderr `STORE_FAILED_MESSAGE.format(name=...)`, return 1); then `drain_fn(build_worker(store))`; close the store in `finally`; return the drain code. `environ=None` means `os.environ`; the `__main__` block passes it explicitly, `sys.exit(main(environ=os.environ))`.
2. Create `tests/worker/test_worker_main.py` with these unit tests (no database, no real signals except in the one test below):
   - `test_drain_returns_zero_when_step_once_is_false` (AC-7): fake steppable, `drain` returns 0 after exactly one `step_once` call.
   - `test_a_signal_during_a_step_stops_the_drain` (AC-8): a fake `step_once` sends itself `SIGTERM`; `drain` returns 143 with no further `step_once` call; `signal.getsignal(SIGTERM)` and `SIGINT` equal their values before `drain`.
   - `test_a_step_exception_returns_one_with_the_class_name_only` (AC-9): `RuntimeError("secret-ish detail")` makes `drain` return 1 and print exactly `Worker stopped: RuntimeError.`; the detail text is not printed.
   - `test_main_refuses_without_database_url` (AC-10): returns 2 with exactly `DB_URL_REFUSED_MESSAGE`.
   - `test_module_entrypoint_refuses_with_an_empty_environment` (wiring): `subprocess.run([sys.executable, "-m", "bureau.worker.main"], cwd=<repository root from Path(__file__)>, env={}, capture_output=True, text=True, timeout=30)` exits 2 with stderr exactly `DB_URL_REFUSED_MESSAGE` plus newline. No database, no signal.
   - `test_store_factory_error_prints_class_name_only` (AC-24 worker): injected factory raises `psycopg.ProgrammingError("bad conninfo password=leak-canary host=db.atlas-service.invalid")`; return 1, stderr exactly `Could not open the database (ProgrammingError).`, neither `leak-canary` nor the host in either stream, `drain_fn` never called.
3. Cleanroom (AC-20): no IP literals are needed here; use `*.invalid` hosts only.


> **Amendment (Conductor, after the build review of prompt 01; binding, supersedes `_default_store_factory` above).** Mirror `open_store` in `src/bureau/api/main.py` without importing from `bureau.api`: the worker's `_default_store_factory(dsn)` silences the `psycopg.pool` logger (NullHandler, `propagate=False`), builds `PostgresStore(dsn, min_size=1, max_size=4)`, then calls `get_routing_snapshot()` once; on any exception it closes the store and re-raises, so `main` prints `STORE_FAILED_MESSAGE` with the class name only and returns 1. Add a test that runs the real default factory against a malformed DSN and asserts exit 1, the fixed message, and no DSN fragment in stdout, stderr or captured logging; mutation-verify dropping the round trip and dropping the logger silencing. If `src/bureau/api/main.py` fails fast on a malformed DSN before building the pool, mirror that too.

## Checkpoint (green before 05)

Seams under test: `bureau.worker.main.drain` (exit-code map, signal handling, handler restore) and `main` (refusal and store-failure output). Load `docs/conventions/tdd-seams.md` and mutation-verify before handoff (for example: return 0 on a signal, skip the handler restore, or print the exception text, and confirm a test goes red).

```bash
uv run ruff check .
uv run mypy src ops tests
uv run pytest -v tests/worker/test_worker_main.py
uv run pytest -v
git diff --quiet main -- tests/api/test_mcp_and_e2e_build_review_cold.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/services/test_intake_routing_unit.py tests/api/test_auth_off_by_default.py tests/api/test_auth_gate.py tests/api/test_auth_config.py tests/test_layering.py tests/schema/test_schema_catalog.py && echo guards-unchanged
```

Guard node ids in `00-index.md` "Guard tests" pass, files unedited (AC-18, AC-19); `tests/test_layering.py` stays green with the new `src/bureau/worker/main.py` (AC-20); diff adds only the two new files.
