# Plan 09 — Minimal Entrypoints and First Live `build-review-cold` Job


- **Campaign Run:** `2d`
- **Milestone / Criteria:** Milestone 2 (owns no new `AC`; live proof of `AC-3`, `AC-4`, `FR-2`)
- **Depends on:** `2b` merged
- **Primary Owner Domain:** Backend (`The Systemsmith`), live step with `The Mechanic`

## 1. Objective
Make Manifold startable with the least code that is safe to run on a developer machine, then run one real job through it. Two entrypoints, both thin: an API server that only starts authenticated and on loopback, and a worker command that drains the queue and exits. Then one operator-gated live `build-review-cold` job on a throwaway repository, with the accounting and parking outcomes checked from database state.

## 2. Scope & Chunks
1. **C1 — Authenticated loopback API entrypoint (`Systemsmith`):**
   - Add `src/bureau/api/main.py`: build the store from `BUREAU_DATABASE_URL`, build the auth config from the environment (using 2b's loader if it ships one, otherwise adding `AuthConfig.from_env` here), call `create_app(...)` with `auth` set and every optional adapter (webhook secret, notifier, external context, probe client) left at its default, and serve with `uvicorn` on `127.0.0.1`.
   - Startup refuses, with a fixed message and a non-zero exit, when the auth config is missing or invalid, or when the bind host is not loopback (*red if the entrypoint can ever reach `create_app` with `auth=None`*).
   - Add `ops/dev_token.py`: mint a short-lived HS256 bearer from the configured secret, for local operator use only; refuses when the config uses JWKS.
   - No env read is added to `create_app`; the entrypoint stays the only place that reads the environment, as the existing comment in `app.py` requires.
2. **C2 — Drain-and-exit worker command (`Systemsmith`):**
   - Add `src/bureau/worker/main.py`: construct `StepWorker` with the real `ClaudeCliProvider`, the Git worktree manager and the GitHub delivery transport, call `step_once()` until it returns `False`, exit 0. A `SIGTERM` handler lets the current step finish its `finally` accounting and then exits.
   - Tests with the scripted provider: empty queue exits 0 without claiming; one queued job is processed exactly once; `SIGTERM` during a spawn leaves zero `started` rows (*red if a drain run exits with an open spawn or a held lease*).
   - Add a `live` pytest marker, deselected by default and in CI, for the G1 check script only.
3. **G1 — One live job, `[EXTERNAL-ACTION]` (`Mechanic`, operator go):**
   - Park with: the two commands to start the API and drain the worker, the `project_upsert` and `run_create` calls for a throwaway private repository the operator names at the gate, the fixed task text (add one pure function and its test), the `ops/dev_token.py` step that gives the operator a bearer for those calls, and the current usage readings.
   - On the operator's go in that session: run it once, then run `ops/first_live_check.py` (added in this chunk), which reads the database and the process table and prints pass or fail per exit criterion.
   - Add `ops/run_report.sql`: one read-only query set that reports a run's spawns (role, configured and actual model, attempt, rework, turns, five token counts, wall time), verdicts and findings by severity, gate runs with duration and outcome tag, and parked time per checkpoint, from the database alone. Known gaps to confirm: dollar cost, usage-percentage readings, cost per prompt or plan unit, worker active time. Run it on the live job and list every figure the schema cannot answer as a gap, so later runs (`3a`, `3b`, the `4a` replay harness) close them before more data is recorded in the wrong shape.
   - **Hard Gate:** do NOT create repositories, issues or pull requests, or start a real spawn, without the operator's go. No retries without a second go.

## 3. What this plan leaves for Plan 08
Plan 08 C1 keeps the production shape: the long-running `SIGTERM` polling loop with a heartbeat file, `Dockerfile`, compose and `.env.example`. It extends the two files added here instead of creating them, and it keeps the env wiring for the webhook secret, the notifier (with its log redaction and overall timeout), the external-context bridge (issue 9), the Host allowlist and the non-loopback bind behind a reverse proxy.

## 4. Acceptance & Exit Criteria
- Entrypoint tests pass on Postgres 17 CI with `ruff` and `mypy --strict` clean.
- After the live job: zero `spawns` rows in `started` for the run and every row carries non-zero token counts; the verdict's head SHA and diff hash match the pushed branch; no leased `worker_jobs` row; no worker or `claude` process left alive.
- Spawn count, tokens per spawn, wall time and observed quota change are written into the `2d` run log.
