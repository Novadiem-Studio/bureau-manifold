# Supervisor Live State — Keep Under 120 Lines

Charter: `SUPERVISOR.md`. Plan index: `INDEX.md`.
When this file grows past ~120 lines, rotate older ticks into `HANDOFF.md`.

## Active Run

**`2d`** next, unblocked (not yet launched). Run card `runs/2d-entrypoints-first-live-run.md`, plan `docs/plans/todo/09-entrypoints-and-first-live-run.md`.

- Session: none adopted yet; the next Envoy adopts and launches `2d`.
- RUN_DIR: _(created at `2d` launch under `.bureau/runs/`)_
- Branch / issue / PR: _(none open for `2d`)_
- Last verified: Run `2b` merged via PR `#15` (`3283459`), CI `verify` green on `ebba56a` (732 passed) and on `be7e280`.

## Parallel Eval

None. Held-out replay trials wait until `4a` (`ops/replay.py`) lands and the operator explicitly opens eval token spend.

## Latest Tick

2026-12-12 00:33 MST: `2b` merged (`3283459`) on the operator's go, after the Delegate's 05-1 PROCEED paired with the green final gate. Follow-ups #20 to #26 filed. 2b checkpoint history moved to the run card.

### Earlier

2026-12-07 11:55 pm MST: weekly 80%, session 62%. Run 2b paused at the checkpoint 04 boundary. Operator notified.

2026-12-07 03:15 MST: `2a` merged after the Envoy's second-pass cold review (PROCEED, paired with the green final gate on `545e7a8`). Usage weekly 32%, session 8%. Follow-ups #7 to #11 filed.

## Outstanding

- Next Envoy: adopt via `scripts/run-series-resolve.sh`, check weekly/session quota `< 80%`, launch Run `2d`. Its live job needs the operator's go.
- Open follow-ups: #7, #10, #11 (from `2a`); #9 and #20 to #26 (from `2b`). #9, #20, #21, #24 and #25 belong with plan 08; plan 09 takes only the minimal loopback entrypoint.
