# Job 09 — entrypoints and first live run · execution prompts

Canonical plan: `../09-entrypoints-and-first-live-run.md` (read it first). Run-local requirements (R-1..R-15), acceptance criteria (AC-1..AC-25, with AC-13b) and design decisions (D-1..D-16) live in the run's `spec.md`; the prompts cite them by ID.

## How to run

Execute 01 to 10 in order. Do not start a step until the previous checkpoint is green. Prompt 10 is an operator-gated external action and is never run by the build loop.

- **Shipped analogs to mirror:** `ops/migrate.py` (argparse, `main(argv) -> int`, fixed `Refused:` lines, exit 2, direct `psycopg.connect(..., connect_timeout=5)`); `AuthConfig.from_env` in `src/bureau/api/auth.py`; `_StubStore` and `_assert_fixed_401` in `tests/api/test_auth_gate.py`; token helpers in `tests/api/_auth_tokens.py`; the real-`SIGTERM` subprocess test in `tests/providers/test_spawn_accounting.py`; the scripted e2e in `tests/api/test_mcp_and_e2e_build_review_cold.py`.
- **Single sub-app:** this repo (Python, FastAPI, Postgres 17). One branch, one draft PR, CI on `[self-hosted, ci-box]`.
- **Test commands:** `uv run ruff check .`, `uv run mypy src ops tests`, `uv run pytest -v`. Postgres-marked tests need `BUREAU_TEST_ADMIN_DATABASE_URL=<local-admin-dsn>`; without it they skip locally and must run on CI (`CI=true` fails instead of skipping).
- **Coder context:** load `novadiem-engineering`. Tiers follow `model-routing.json`; escalate through that file, never ad hoc.
- **Seams:** where a checkpoint names seams, load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify the seam tests before handoff.

## Guard tests (every build prompt, 01 to 09)

These stay green and their files stay unedited. Every build prompt's checkpoint runs this pair, and the whole run holds it:

```bash
git diff --quiet main -- tests/api/test_mcp_and_e2e_build_review_cold.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/services/test_intake_routing_unit.py tests/api/test_auth_off_by_default.py tests/api/test_auth_gate.py tests/api/test_auth_config.py tests/test_layering.py tests/schema/test_schema_catalog.py && echo guards-unchanged
uv run pytest -v "tests/api/test_mcp_and_e2e_build_review_cold.py::test_interview_is_documented_as_optional_with_run_create_the_direct_path" "tests/api/test_mcp_and_e2e_build_review_cold.py::test_bare_root_mcp_and_build_review_cold_end_to_end" "tests/repositories/test_interview_store.py::test_interview_run_enqueues_nothing_while_direct_run_enqueues_one" "tests/worker/test_intake_guard_and_brief.py::test_run_create_brief_and_task_md_are_unchanged" "tests/services/test_intake_routing_unit.py::test_finish_interview_on_a_run_create_run_is_wrong_phase_before_any_other_read" "tests/api/test_auth_off_by_default.py::test_no_auth_config_means_no_bearer_middleware_and_an_open_api" tests/api/test_auth_gate.py tests/api/test_auth_config.py tests/test_layering.py tests/schema/test_schema_catalog.py
```

`run_create` stays the direct enqueue path: no interview, no grill gate. No prompt edits `src/bureau/api/app.py`, `src/bureau/api/auth.py`, `src/bureau/worker/runner.py`, anything under `src/bureau/providers/` or `src/bureau/repositories/`, `migrations/`, or `.github/workflows/ci.yml`. A coder who finds one needs a change stops and reports it.

## Steps

### Phase 1: Entrypoints
- **01** — The Systemsmith · bureau.api.main: loopback and auth-gated API entrypoint (AC-1, AC-2, AC-3, AC-5, AC-24 API)
- **02** — The Systemsmith · tests: every route refuses without a bearer (AC-4)
- **03** — The Systemsmith · ops.dev_token: HS256 dev bearer (AC-6)
- **04** — The Systemsmith · bureau.worker.main: drain-and-exit worker, unit seams (AC-7, AC-8, AC-9, AC-10, AC-24 worker)
- **05** — The Systemsmith · worker Postgres tests: empty queue, one job, SIGTERM mid-spawn and mid-gate (AC-11, AC-12, AC-13, AC-13b). Integration checkpoint P1 returns here.

### Phase 2: Evaluation tooling
- **06** — The Systemsmith · ops/run_report.sql and its read-only test (AC-14)
- **07** — The Systemsmith · ops.first_live_check: seven criteria, fixed output, unit seams (AC-15, AC-24 check)
- **08** — The Systemsmith · first_live_check Postgres tests: pass, tampers, report, unknown slug (AC-16, AC-25)
- **09** — The Systemsmith · `live` marker and the one live test (AC-17). Integration checkpoint P2 returns here.

### Phase 3: Live job
- **10** — The Mechanic · G1 live `build-review-cold` job on a throwaway private repository (AC-21, AC-22, AC-23). `[EXTERNAL-ACTION CHECKPOINT]`, `Release-step: yes`, operator go only. The operator confirmations, cost note and usage readings belong to the Conductor's G1 gate brief, delivered before the go; prompt 10 starts after the go.

Every build prompt (01 to 09) also owns AC-18 (ruff, mypy, pytest green; no postgres skip on CI), AC-19 (guard tests unchanged and green) and AC-20 (cleanroom; the IP-literal allowlist is in each prompt that touches IPs).

## Non-negotiable gotchas

- **Cleanroom (public repo).** No personal path, hostname, IP, credential, account email or session link in any tracked file or test. Fixtures use `acme-org/atlas-service`, `*.invalid`, and RFC 5737 `192.0.2.x`. The only IP literals the diff may carry are: `127.0.0.1`, `127.0.0.2`, `::1` (accepted); `0.0.0.0`, `::`, `192.0.2.10`, `[::1]`, `::ffff:127.0.0.1`, `::1%lo0`, `0:0:0:0:0:0:0:1`, `127.1`, `127.000.000.001` (refused test inputs); other `192.0.2.x`. No hostname outside `*.invalid`, `github.com`, and `localhost`/`LOCALHOST` as refused inputs.
- **No environment read in `create_app`.** Only the `main` modules read the environment (R-3). Open mode stays reachable from tests that call `create_app` directly.
- **Fixed messages only.** Refusals and failures print fixed strings to stderr, never a configured value, DSN fragment, exception text, path or remote URL.
- **Null defaults stay null:** webhook secret, notifier, external-context bridge, probe client. Host allowlist, polling loop, heartbeat file and containers belong to run 4b.
- **Guard file helpers.** New tests import `_ScriptedBuildAndColdReviewProvider` and `_init_bare_repo_with_seed_code` from `tests.api.test_mcp_and_e2e_build_review_cold` without editing that file.
- **Signals.** Long-lived processes run as `.venv/bin/python -m ...`, never under `uv run`.
- **Entrypoint wiring.** Every `main` takes `environ: Mapping[str, str] | None`; `None` means `os.environ`, and each `__main__` block passes `os.environ` explicitly. Each entry module (`bureau.api.main`, `bureau.worker.main`, `ops.dev_token`, `ops.first_live_check`) gets one subprocess smoke test that runs `[sys.executable, "-m", <module>, ...]` from the repository root with `env={}` and asserts exit 2 and the fixed refusal on stderr, so a `__main__` wiring miss fails CI rather than G1.
- **Ruff `S603`/`S607` in `ops/`.** `per-file-ignores` cover only `tests/**`, `src/bureau/providers/**` and `src/bureau/worker/**`, and only prompt 09 edits `pyproject.toml`. A `subprocess` call in `ops/first_live_check.py` carries an inline `# noqa: S603` / `# noqa: S607` with a one-line reason (fixed argv, no shell).
- **No migration, table, column, endpoint or dependency** in this run.

## Coupling seams

All build prompts are one coder (The Systemsmith), so there is no cross-coder seam. Two in-run contracts matter:
- **`load_auth` / `build_app`** (built in 01) are consumed by 02 and 03. Smoke: `uv run pytest -v tests/api/test_api_entrypoint.py`.
- **`drain`, `build_worker`, `DB_URL_REFUSED_MESSAGE`** (built in 04) are consumed by 05 and 08. Smoke: `uv run pytest -v tests/worker/test_worker_main.py`.
- **`ops/run_report.sql`** (built in 06) is consumed by 07, whose `run_report(conn, run_id)` executes it for `--report`; both are exercised in 08. 06's test keeps its own test-local executor and is not edited after 06. Smoke: `uv run pytest -v tests/ops/test_run_report.py`.
- **`ops.first_live_check.run_git` and `ps_reader`** (built in 07) are the seams 08 patches. Smoke: `uv run pytest -v tests/ops/test_first_live_check.py`.
- Prompt 10 consumes everything: it runs only on code that is CI-green on Postgres 17 at the PR head.
