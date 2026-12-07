# Supervisor Live State — Keep Under 120 Lines

Charter: `SUPERVISOR.md`. Plan index: `INDEX.md`.
When this file grows past ~120 lines, rotate older ticks into `HANDOFF.md`.

## Active Run

**`2b`** next, unblocked (not yet launched). Run card `runs/2b-webhook-ops-auth.md`, plan `docs/plans/todo/03-webhook-ops-and-auth.md`.

- Session: none adopted yet; the next Envoy adopts and launches `2b`.
- RUN_DIR: _(created at `2b` launch under `.bureau/runs/`)_
- Branch / issue / PR: _(none open for `2b`)_
- Last verified: Run `2a` merged via PR `#6` (`926b9bb`), CI `verify` green on head `545e7a8` (182 tests, Postgres 17).

## Parallel Eval

None. Held-out replay trials wait until `4a` (`ops/replay.py`) lands and the operator explicitly opens eval token spend.

## Latest Tick

2026-12-07 03:15 MST: `2a` merged after the Envoy's second-pass cold review (PROCEED, paired with the green final gate on `545e7a8`). Usage weekly 32%, session 8%. Follow-ups #7 to #11 filed.

## Outstanding

- Next Envoy: adopt via `scripts/run-series-resolve.sh`, check weekly/session quota `< 80%`, launch Run `2b`.
- Open follow-ups from `2a`: #7, #8, #9, #10, #11. Fold any that fit into `2b` scope; #9 belongs with plan 08.
