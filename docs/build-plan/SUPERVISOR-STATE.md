# Supervisor Live State — Keep Under 120 Lines

Charter: `SUPERVISOR.md`. Plan index: `INDEX.md`.
When this file grows past ~120 lines, rotate older ticks into `HANDOFF.md`.

## Active Run

None. Next unblocked product run in `INDEX.md` is **`2a`** (`runs/2a-seams-interview-mcp.md`, plan `docs/plans/todo/02-interview-and-external-bridge.md`).

- Session: _(unassigned)_
- RUN_DIR: _(created at `2a` launch under `.bureau/runs/`)_
- Branch / issue / PR: _(none open; Milestone 1 merged on `main` `4cee406`)_
- Last verified: Milestone 1 (`1`) merged via PR `#2` (`4cee406`), CI green on `postgres:17-alpine`.

## Parallel Eval

None. Held-out replay trials wait until `4a` (`ops/replay.py`) lands and the operator explicitly opens eval token spend.

## Latest Tick

_Campaign staged and ready for first Envoy adoption at Run `2a`._

## Outstanding

- Adopt campaign via `scripts/run-series-resolve.sh`, verify weekly/session quota `< 80%`, and launch Run `2a` (`execute-plan` on `docs/plans/todo/02-interview-and-external-bridge.md`).
