# Project Context

## Project Name
The Bureau: Manifold (2.0)

## The Idea
Manifold is the Postgres 17, deterministic-worker rewrite of The Bureau multi-agent software delivery framework. It replaces flat-file run coordination with an interview-first spec ratification flow, burst-and-park job leases, isolated `/tmp` `O_NOFOLLOW` clean-room cold reviews, guaranteed per-spawn token accounting, a bare-root Streamable HTTP MCP server, and a 4-zone Next.js operator console, while cooperating loosely with external memory and work-tracking services (such as `rheoStream` `Recallatron` and `Current`) over MCP and webhooks.

## Mode
`existing project`

## Technical Constraints
- **Python backend (pinned exact versions in `pyproject.toml`):** Python `>=3.12,<3.13` managed by `uv` (`anyio==4.16.0`, `cryptography==50.0.2`, `fastapi==0.165.0`, `markdown-it-py==4.4.0`, `mcp==2.3.0`, `psycopg[binary]==3.3.6`, `psycopg_pool==3.3.3`, `pydantic==2.14.1`, `pyjwt==2.15.1`, `uvicorn==0.54.0`; dev: `httpx2==2.16.2`, `mypy==2.4.1`, `pytest==9.1.1`, `ruff==0.17.6`). Do not introduce ORMs, Alembic, or `FastMCP`.
- **Web console (`web/`, Milestone 2 Run `2c`):** `pnpm@9.15.9`, `next@16.4.6`, `eslint-config-next@16.4.6`, `react@19.3.0`, `react-dom@19.3.0`, `tailwindcss@4.3.3`, `@tailwindcss/postcss@4.3.3`.
- **Database rules:** Normalized Postgres 17 (`schema bureau`), numbered forward-only plain SQL migrations in `migrations/NNNN_*.sql` applied by `ops/migrate.py` under non-superuser `bureau_owner`. Zero SQL functions, triggers, procedures, views, or `DO` blocks. All internal PKs are `bigint GENERATED ALWAYS AS IDENTITY`. Zero searchable `json`/`jsonb` columns (`commands.raw_payload` is the sole unqueried ingest provenance column).
- **Public-repo cleanroom:** `Novadiem-Studio/bureau-manifold` is a public repository (published for inspection, all rights reserved). Never commit internal deployment hostnames, IP addresses, credentials, personal session URLs, or private datasets anywhere in code, SQL, tests, or documentation.

## Existing Codebase Notes
- Milestone 1 (`AC-1..AC-4`) is merged on `main` (`4cee406`):
  - `migrations/0001_initial.sql`, `ops/bootstrap_roles.sql`, `ops/migrate.py`
  - `src/bureau/models.py`, `src/bureau/exceptions.py`
  - `src/bureau/repositories/` (`protocols.py`, `postgres.py` — the **only** package allowed to import `psycopg` / `psycopg_pool` or write SQL, enforced by `tests/test_layering.py`)
  - `src/bureau/rules/` (`routing.py`, `risk_surfaces.py`, `pairing.py`, `verdict.py` — pure functions, zero I/O)
  - `src/bureau/providers/` (`base.py` `GuaranteedSpawnRunner` + `SIGTERM` trap, `claude_cli.py`)
  - `src/bureau/worker/` (`stager.py`, `git_ops.py`, `github_delivery.py`, `runner.py`)
  - `src/bureau/services/control_plane.py`
  - `src/bureau/api/` (`app.py`, `serializers.py`, `mcp_server/` serving bare-root `POST /` and `/mcp`)

## Workspace Map (existing / multi-repo projects)
- **Name:** `bureau-manifold` (backend + control plane)
  - **Path:** repo root (`src/bureau/`, `migrations/`, `ops/`, `tests/`)
  - **Purpose:** Postgres 17 repositories, pure rules, clean-room cold review stager, deterministic step worker, FastAPI `/v1/*` routes, and bare-root MCP server
  - **Stack:** Python 3.12, FastAPI 0.165.0, mcp 2.3.0, psycopg 3.3.6, Postgres 17
  - **Local context:** `AGENTS.md` / `CLAUDE.md`, `docs/spec.md`
- **Name:** `web` (operator console, added in Run `2c`)
  - **Path:** `web/`
  - **Purpose:** 4-zone operator console, text + opt-in ElevenLabs Voice intake interview drawer, written `spec v1` ratification gate, live run chat, and Ops probes view
  - **Stack:** Next.js 16.4.6, React 19.3.0, Tailwind CSS 4.3.3, TypeScript 5, pnpm 9.15.9
  - **Local context:** `AGENTS.md`, `docs/spec.md`

## Git integration (execute / build runs)
- **Integration branch:** `main`
- **Delivery policy:** `github`
- **GitHub merge method:** `merge`
- **CI on pull requests:** yes

## Integration gate (build runs)

```json integration_gate
{"cadence": "phase", "every_n_prompts": 4, "ci_covers_full_suite": true, "local_only_gates": []}
```

## Risk tags (bureau-lite runs)

```json risk_tags
{
  "tags": [
    {"id": "db-migrations", "level": "review", "paths": ["migrations/**", "ops/**", "src/bureau/repositories/**"]},
    {"id": "cleanroom-stager", "level": "review", "paths": ["src/bureau/worker/stager.py", "src/bureau/rules/verdict.py", "src/bureau/providers/**"]},
    {"id": "mcp-and-auth-gate", "level": "review", "paths": ["src/bureau/api/mcp_server/**", "src/bureau/api/auth*"]}
  ]
}
```

## References
- System specification: `docs/spec.md`
- Envoy campaign & run cards: `docs/build-plan/INDEX.md`
- Scoped `execute-plan` plan documents: `docs/plans/todo/`
