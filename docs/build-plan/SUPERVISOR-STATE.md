# Supervisor Live State — Keep Under 120 Lines

Charter: `SUPERVISOR.md`. Plan index: `INDEX.md`.
When this file grows past ~120 lines, rotate older ticks into `HANDOFF.md`.

## Active Run

**`3a`** next, unblocked (not yet launched). Run card `runs/3a-planning-workflows-ast.md`, plan `docs/plans/todo/05-planning-workflows-and-ast-preflight.md`.

- Session: none adopted yet; the next Envoy adopts and launches `3a`.
- RUN_DIR: _(created at `3a` launch under `.bureau/runs/`)_
- Branch / issue / PR: _(none open for `3a`)_
- Last verified: Run `2d` merged via PR `#30` (`ae3be48`), CI `verify` green on `eab8dd4` (812 passed); first live `build-review-cold` job passed 7 of 7 checks.

## Parallel Eval

None. Held-out replay trials wait until `4a` (`ops/replay.py`) lands and the operator explicitly opens eval token spend.

## Latest Tick

2026-12-16 09:22 MST: `2d` merged (`ae3be48`) after the Envoy's second-pass cold Challenger PROCEED, paired with the green final gate on `eab8dd4`. G1 ran once on the operator's go and passed. Usage weekly 49%, 5-hour 27%. Follow-ups #31 to #47 filed.

### Earlier

2026-12-15 21:12 MST: parked at G1. Checkpoints 02 to 04 PROCEED; phases 1 and 2 built, CI `verify` green on `7770ca0` (812 passed). 5-hour usage 92%, weekly 45%, so the live job waits for the 5-hour reset (22:50 MST) as well as the operator's go.

2026-12-14 22:07 MST: paused at the checkpoint 02 boundary, 5-hour usage 83% (weekly 27%). Checkpoint 01 PROCEED; prompt folder built (Challenger r1 0 blockers, r2 1 blocker fixed). Cold review 02 not yet run. Operator notified.

2026-12-12 00:33 MST: `2b` merged (`3283459`) on the operator's go, after the Delegate's 05-1 PROCEED paired with the green final gate. Follow-ups #20 to #26 filed. 2b checkpoint history moved to the run card.

2026-12-07 11:55 pm MST: weekly 80%, session 62%. Run 2b paused at the checkpoint 04 boundary. Operator notified.

2026-12-07 03:15 MST: `2a` merged after the Envoy's second-pass cold review (PROCEED, paired with the green final gate on `545e7a8`). Usage weekly 32%, session 8%. Follow-ups #7 to #11 filed.

## Outstanding

- Next Envoy: adopt via `scripts/run-series-resolve.sh`, check weekly/session quota `< 80%`, launch Run `3a`.
- Open follow-ups: #7, #10, #11 (from `2a`); #9 and #20 to #26 (from `2b`); #31 to #47 (from `2d`). #9, #20, #21, #24, #25, #44 and #47 belong with plan 08 (`4b`); #40 and #46 with `3b`; the report gaps #31 to #39 and #45 with `3a`, `3b` or `4a` as each issue says.
