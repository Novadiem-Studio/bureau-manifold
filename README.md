# The Bureau: Manifold

**Release 2.0 ("Manifold")** — remote, Postgres-backed multi-agent software delivery with clean-room cold review, cryptographic artifact binding, and burst-and-park checkpoint execution.

Succeeds the 1.x flat-file *Folio* series ([Novadiem-Studio/bureau](https://github.com/Novadiem-Studio/bureau)).

## Status and license

This is Novadiem Studio's engineering control plane, published for inspection while in active development. It is not a supported self-serve product and carries **no open-source license** (all rights reserved).

## Architecture at a glance

- **Postgres 17 state & immutable artifacts (`migrations/`, `src/bureau/repositories/`):** Normalized relational tables (`bigint` identity primary keys, forward-only plain SQL migrations via `ops/migrate.py`, zero business logic in SQL) replace flat `state.json` and `log.md` files. Every spec, plan, prompt, and diff version is stored immutably with its SHA-256 digest.
- **Burst-and-park step worker (`src/bureau/worker/`):** Claims runnable jobs with `FOR UPDATE SKIP LOCKED`, manages bare Git mirrors and per-run worktrees, runs clean-room subprocesses (`claude -p` / `codex exec`) inside isolated process groups, records exact token usage in a `finally` guard on every exit path, and exits cleanly whenever a run parks on a human checkpoint.
- **Clean-room cold review (`src/bureau/worker/stager.py`):** Stages only declared review inputs into `/tmp` outside all Git trees with `O_NOFOLLOW` regular-file checks and `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`, binding verdicts to exact SHA-256 manifests and Git `HEAD` digests.
- **Stateless Conductor judgment (`src/bureau/worker/conductor.py`):** Standard workflow transitions, retries, S1-S5 risk-surface checks, and gates run as deterministic Python code; The Conductor model is invoked only for bounded `triage`, `adjudicate`, and `converse` calls.
- **Bare-root MCP & REST control plane (`src/bureau/api/`):** FastAPI REST endpoints alongside a stateless Streamable HTTP MCP server (`POST /` on its dedicated `mcp.` host, `guide_get` listed first, object-first tool names).

## Layout

- `docs/spec.md` — full system specification and Milestone 1-4 acceptance criteria (`AC-1..AC-14`).
- `docs/build-plan/INDEX.md` — Milestone 2-4 run-series index, supervisor charter, and per-run cards (`2a..4b`).
- `docs/plans/todo/` — scoped `execute-plan` documents (`02..08`) for Milestones 2-4.
- `migrations/` — numbered forward-only SQL migrations (`0001_initial.sql`, ...).
- `ops/migrate.py` — checksum-verified, advisory-locked migration runner (runs as a non-superuser owner role).
- `src/bureau/rules/` — pure domain functions (workflow transitions, tier routing, risk surfaces, SHA pairing).
- `src/bureau/repositories/` — the sole layer that imports `psycopg` or executes SQL.
- `src/bureau/providers/` — `RuntimeProvider` seam for headless CLI and API runtimes.
- `src/bureau/services/` — application services shared by REST routes, MCP tools, and the worker.
- `src/bureau/worker/` — job lease loop, clean-room packet stager, worktree/PR delivery, and gate runner.
- `src/bureau/api/` — FastAPI application and bare-root MCP server.
- `tests/` — schema catalog checks, layering checks, and red-first Milestone verification suites.

## Running checks locally

Requires Python 3.12, `uv`, Git, and a local Postgres 17 instance for database tests:

```bash
uv sync
uv run ruff check .
uv run mypy src ops tests
BUREAU_TEST_ADMIN_DATABASE_URL="postgresql://postgres:postgres@127.0.0.1:5432/postgres" uv run pytest
```
