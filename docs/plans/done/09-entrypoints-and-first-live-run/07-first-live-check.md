# 07 — bureau-manifold: `ops.first_live_check` (seven criteria, fixed output)

Coder: The Systemsmith (model tier strong, `opus`)
Execution-profile: role-default
Plan: `../09-entrypoints-and-first-live-run.md` Phase 2 C3 (check script). Run spec: R-11, D-12, D-13, Drift F-12 and F-13, Edge cases, AC-15, AC-24 (check part), AC-22/AC-25 print paths. Analog to mirror: `ops/migrate.py` (direct `psycopg.connect(..., connect_timeout=5)`, `Could not connect (<Class>).`, `main(argv, out) -> int`); the diff recipe `capture_diff` in `src/bureau/worker/git_ops.py`. `ops/` may import `psycopg` directly (`tests/test_layering.py` scans `src/bureau` only).
Reviewability: new `ops/first_live_check.py` and new `tests/ops/test_first_live_check.py` (unit tests plus one subprocess wiring smoke in this prompt; Postgres tests are prompt 08); no generated files. The output of this script is pasted into a public run card, so output discipline is the review focus.

## Do

1. Create `ops/first_live_check.py` (contract):
   - Define its own `DB_URL_REFUSED_MESSAGE = "Refused: BUREAU_DATABASE_URL is not set."`; do not import `bureau.api.main`.
   - `read_process_table() -> str`: runs `ps -A -o pid=,command=` (fixed argv, no shell, `capture_output=True`, `text=True`, `timeout=60`).
   - `run_git(args: list[str], *, cwd: str | None = None) -> subprocess.CompletedProcess[str]`: the single git seam. Runs `["git", *args]` with no shell, `capture_output=True`, `text=True`, `timeout=60`, `env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}`. It lets `OSError` and `subprocess.TimeoutExpired` propagate; the calling criterion maps a non-zero exit, `OSError` or timeout to its fixed reason. Every git call in the module goes through `run_git` looked up as a module global, so prompt 08 patches `ops.first_live_check.run_git` to count or forbid calls.
   - `find_leftover_processes(ps_text: str, self_pid: int) -> list[tuple[int, str]]`: a worker is a line containing `bureau.worker.main`; a run-started `claude` is a line containing `claude`, `-p`, `--output-format json` and `--no-session-persistence`. Exclude `self_pid`, an interactive `claude`, and a `grep claude` line. Return only `(pid, kind)`, never the command line. Keep this host-wide fingerprint exactly as D-13 and AC-15 fix it: the check runs after the worker has exited, so its children can no longer be told apart by parent pid or process group. An unrelated headless `claude -p ... --no-session-persistence` elsewhere on the host is a fail-safe false `FAIL` (spec Edge cases); prompt 10 makes "no other such process on the host" an operator precondition.
   - `run_report(conn, run_id) -> list[tuple[list[str], list[tuple[Any, ...]]]]`: `select set_config('bureau_report.run_id', %s, false)`, execute `ops/run_report.sql` once, walk `cursor.nextset()`, return (column names, rows) per section.
   - `main(argv=None, environ=None, *, ps_reader: Callable[[], str] = read_process_table) -> int` with `--run-slug` (required), `--remote-url` (default `https://github.com/<projects.github_repo>.git`), `--report`. Arguments parse first; then `environ=None` means `os.environ`. The `__main__` block passes it explicitly, `sys.exit(main(environ=os.environ))`.
   - Ruff: `S603`/`S607` are not ignored under `ops/` and `pyproject.toml` belongs to prompt 09, so the two `subprocess.run` lines carry inline `# noqa: S603, S607` with a short reason (`fixed argv, no shell`). Add no `per-file-ignores` entry.
2. Behaviour:
   - `BUREAU_DATABASE_URL` unset or blank: stderr `DB_URL_REFUSED_MESSAGE`, return 2.
   - One connection, `psycopg.connect(dsn, connect_timeout=5, options="-c default_transaction_read_only=on")`, inside `try`/`except Exception`: stderr `Could not connect (<Class>).`, return 1 (conninfo parse errors included; no DSN fragment).
   - Without `--report`, print seven lines in this order, each `PASS <name>` or `FAIL <name>: <reason>`, and return 0 only if all pass: `run_state` (status not `queued`/`running`), `no_started_spawns`, `spawn_tokens` (at least one `mage` and one `cold_reviewer` spawn; every spawn has non-null turns and five counts, `output_tokens > 0`, `input_tokens + cache_create_tokens + cache_read_tokens > 0`), `verdict_head` (latest `build_diff` verdict `git_head_sha` equals `runs.head_sha` equals the pushed head; one `git ls-remote <remote-url> refs/heads/<runs.branch>` whose result `verdict_diff` reuses), `verdict_diff` (sha256 of `git diff --binary <runs.base_sha>..<pushed head>` run in `runs.worktree_path`, `text=True`, `sha256(stdout.encode("utf-8"))`, equals the verdict's `diff_sha` and the sha256 of the diff artifact the verdict binds), `no_leased_job` (the run's `worker_jobs`), `no_leftover_process`. When `verdict_head` got no pushed head (`remote unreadable` or `branch not on remote`), `verdict_diff` prints `FAIL verdict_diff: no pushed head` and makes no `git diff` call.
   - With `--report`, print only the six report sections (no criteria), each as a `## <section>` line, a tab-separated header row, then tab-separated rows, and return 0.
   - Unknown slug: without `--report`, `FAIL run_state: run not found` then `FAIL <name>: no run` for the other six, return 1, and no git or `ps` call is made; with `--report`, `Run not found.` on stderr, nothing on stdout, return 1.
3. Output discipline (D-13, AC-20, public repo): every reason is one of a fixed set of module constants, plus counts and spawn or job ids from the database and pids from `ps`. Git reasons: `branch not on remote`, `remote unreadable`, `no pushed head` (verdict_diff only, see above) (any `git ls-remote` non-zero exit, `OSError` or timeout), `pushed head differs`, `worktree missing`, `diff unavailable` (any `git diff` non-zero exit, `OSError` or timeout, including a pushed head the worktree lacks), `diff hash differs`, `artifact hash differs`. Every git call goes through `run_git`; its stderr is discarded, never printed or logged. Never print the remote URL, worktree path, branch name or DSN. No exception escapes `main`: an unexpected `Exception` inside a criterion prints `FAIL <name>: check error (<Class>)`.
4. Create `tests/ops/test_first_live_check.py` with unit tests only (no network, no database):
   - `test_process_fingerprints` (AC-15): invented `ps` lines. Flags `python -m bureau.worker.main` and a `claude -p --output-format json ... --no-session-persistence` line; ignores an interactive `claude`, the checker's own pid, and a `grep claude` line; the returned tuples carry pid and kind only.
   - `test_bad_dsn_prints_class_name_only` (AC-24 check part): `environ={"BUREAU_DATABASE_URL": "host=db.atlas-service.invalid password='leak-canary"}` (unterminated quote, rejected by the conninfo parser before any connection) makes `main` return 1 with exactly `Could not connect (ProgrammingError).` on stderr and neither stream contains `leak-canary` or the host.
   - `test_refuses_without_database_url`: return 2, exactly `DB_URL_REFUSED_MESSAGE`.
   - `test_module_entrypoint_refuses_with_an_empty_environment` (wiring): `subprocess.run([sys.executable, "-m", "ops.first_live_check", "--run-slug", "no-such-run"], cwd=<repository root from Path(__file__)>, env={}, capture_output=True, text=True, timeout=30)` exits 2, stdout empty, stderr exactly `DB_URL_REFUSED_MESSAGE` plus newline.
5. No IP literals are needed in this prompt's files (AC-20); remote URLs in tests are `github.com/acme-org/atlas-service.git` or local bare-repo paths built from `tmp_path`.

## Checkpoint (green before 08)

Seams under test: `ops.first_live_check.find_leftover_processes` and `main` (connection refusal, output discipline, `__main__` wiring); `run_git` and `ps_reader` are the injection seams prompt 08 drives. Load `docs/conventions/tdd-seams.md` and mutation-verify before handoff (for example: let the fingerprint match an interactive `claude`, or print the exception text on connect failure, and confirm a test goes red).

```bash
uv run ruff check .
uv run mypy src ops tests
uv run pytest -v tests/ops/test_first_live_check.py
uv run pytest -v
git diff --quiet main -- tests/api/test_mcp_and_e2e_build_review_cold.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/services/test_intake_routing_unit.py tests/api/test_auth_off_by_default.py tests/api/test_auth_gate.py tests/api/test_auth_config.py tests/test_layering.py tests/schema/test_schema_catalog.py && echo guards-unchanged
```

Guard node ids in `00-index.md` "Guard tests" pass (AC-18, AC-19); diff adds only the two new files (AC-20). The database-backed behaviour (criteria, tampers, report path) is proven in prompt 08; do not mark this chunk accepted until 08 is green.
