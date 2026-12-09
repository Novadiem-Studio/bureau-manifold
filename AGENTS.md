# The Bureau: Manifold (2.0) — Working Notes

Read this file and `docs/spec.md` before changing anything in this repository.

## 1. Public-Repository Cleanroom (Hard Rule)
- This repository (`Novadiem-Studio/bureau-manifold`) is **public** (published for inspection, all rights reserved, no open-source license).
- Zero internal deployment hostnames, private IP addresses, vendor server IDs, credentials, live session URLs, or private datasets may appear in source code, SQL migrations, tests, commit messages, PR descriptions, or documentation.
- Tests use invented fixtures (`acme-org/atlas-service`, `mcp.thebureau.invalid`, etc.) only.

## 2. Architecture & Layering (`tests/test_layering.py`)
- **`src/bureau/rules/`**: Pure deterministic functions only (model routing, fixer escalation rungs, risk surfaces `S1..S5`, terminal SHA pairing, cold verdict validation, Markdown AST preflight). Zero database, subprocess, socket, HTTP, or framework imports.
- **`src/bureau/repositories/`**: The **only** package in `src/bureau/` allowed to import `psycopg` / `psycopg_pool` or embed SQL statements. Higher layers depend strictly on the `Store` protocol (`src/bureau/repositories/protocols.py`).
- **`src/bureau/providers/`**: `RuntimeProvider` protocol + `GuaranteedSpawnRunner` (`SIGTERM`/`SIGINT` trap, process-group cleanup, allowlisted child environment, and guaranteed `finally:` closeout of every `bureau.spawns` row).
- **`src/bureau/worker/`**: `FOR UPDATE SKIP LOCKED` burst-and-park `StepWorker` with background lease heartbeat, bare-cached Git worktrees, `O_NOFOLLOW` clean-room packet stager outside all Git trees, and `ExecutionSandbox` / `CredentialProvider` seams.
- **`src/bureau/services/`**: Application services shared identically across REST `/v1/*`, bare-root MCP tools, and webhook handlers.
- **`src/bureau/api/`**: FastAPI routes (`app.py`, kept without `from __future__ import annotations` so route dependencies resolve cleanly at runtime) + low-level `mcp==2.3.0` stateless Streamable HTTP server (`mcp_server/`).

## 3. Database & Migration Rules (`tests/schema/test_schema_catalog.py`)
- Plain numbered forward-only SQL migrations in `migrations/NNNN_*.sql`, applied via `ops/migrate.py` as non-superuser `bureau_owner` (cluster roles are pre-created once via `ops/bootstrap_roles.sql`). Never edit an applied migration; add `0002_*.sql`, `0003_*.sql`, etc.
- **No business logic in SQL:** zero SQL functions, procedures, triggers, views, materialized views, or `DO` blocks.
- **Normalized tables & right-sized keys:** internal primary keys are `bigint GENERATED ALWAYS AS IDENTITY`. Structured collections use normalized child tables, never searchable `json`/`jsonb` (`commands.raw_payload` is the sole unqueried ingest provenance column).

## 4. MCP & GitHub Delivery Conventions
- **Bare-root MCP:** Dedicated `mcp.<domain>` hosts answer directly at `POST /` (with `/mcp` kept as a local alias). `guide_get` is always listed first, `INSTRUCTIONS <= 2,000` chars, every tool name is **object-first** (`project_upsert`, `interview_start`, `run_create`, `checkpoint_decide`), and error envelopes return fixed strings without echoing caller inputs or tracebacks.
- **Sanitized `/v1` validation errors:** like MCP errors, `/v1` 422 bodies never echo caller input: each field entry carries only `loc` and `msg`, and an unknown key's own name is dropped from its `loc`.
- **Optional spec intake interview (`FR-11`):** The interview is optional. `run_create` is the direct path: it enqueues the run's worker at once, with no interview and no `grill` checkpoint. Runs started with `interview_start` (Claude-via-MCP and ElevenLabs Voice interviews alike) persist spec slots via `interview_answer`, draft `spec.md` via `interview_finish`, and park at a written `grill` ratification checkpoint; only approving that checkpoint enqueues their build worker.
- **External workspace cooperation (`FR-12`):** Cooperation with external memory and work-tracking modules (such as `rheoStream` `Recallatron` and `Current`) happens over standard MCP/webhook adapters (`ExternalContextBridge`) during interviews, warm planning, and lesson closeout — **never** inside Cold Challenger packets.
- **GitHub delivery & merge commits:** Every change ships via `issue -> branch -> draft PR -> green checks + cold review -> GitHub merge commit` (`gh pr merge --merge` / `git merge --no-ff`). **Never squash-merge or rebase-merge.** Push intermediate worktree backups to `refs/backup/<branch>` so PR CI runs only when ready for verification.

## 5. Local Verification Commands
```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
BUREAU_TEST_ADMIN_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres uv run pytest -v
```
