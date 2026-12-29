# Supervisor Live State — Keep Under 120 Lines

Charter: `SUPERVISOR.md`. Plan index: `INDEX.md`.
When this file grows past ~120 lines, rotate older ticks into `HANDOFF.md`.

## Active Run

None. `2c` merged 2026-12-29 05:24 MST (`0ba15db`). Next is `3b`, waiting for the operator's go.

## Parallel Eval

None. Held-out replay trials wait until `4a` (`ops/replay.py`) lands and the operator explicitly opens eval token spend.

## Latest Tick

2026-12-29 05:24 MST: `2c` merged (`0ba15db`) after the Envoy's second-pass cold Challenger PROCEED (0 blockers, 4 warnings), paired with the green final gate on `fe125b4` (whole-PR review 07-2 PROCEED). CI `verify` 1297 passed, `web` 217 passed. Follow-ups #64 to #73 filed. coderabbit-gate reported no CodeRabbit review (app not active on the repo, as for every earlier run; #71). Usage weekly all models 75%, Fable 82%; resets 1 pm Tue. `2c` checkpoint history moved to the run card.
2026-12-28 23:45 MST: operator (relayed by the parent session): "It's only at 81%. It's going to reset tomorrow anyway. It's fine to run it out."
2026-12-27 23:36 MST: `2c` found stopped since 2026-12-26 22:02 MST (an app restart killed the Delegate, Conductor and Architect mid-spec); resumed from `state.json`.
2026-12-26 21:42 MST: Envoy adopted, `2c` launched. Usage weekly 50%, no 5-hour window open.
2026-12-26 10:16 MST: `3a` merged (`414631e`) after the Envoy's second-pass cold Challenger PROCEED (0 blockers, 5 warnings), paired with the green final gate on `ccdd5a0`. PR body Risks corrected before merge. Follow-ups #53 to #59 filed, #33 closed. Loopback test container torn down. Usage weekly 37%.
2026-12-26 10:15 MST: terminal checkpoint 06 verified by the Envoy: PR #52 ready on `ccdd5a0`, CI green (run 51978165993, 1293 passed), final gate in CI mode with final_gate true, cold review 06-1 proceed (hash match with `git diff 390a945..ccdd5a0`), terminal-pairing paired, main untouched, cleanroom grep clean. Envoy second-pass Challenger started on `ccdd5a0`.
2026-12-26 09:55 MST: checkpoint 05 (P3 integration) PROCEED, gate green in CI mode on `dfc4038` (1293 passed, 0 skipped; 1180 + 113 skipped without DB), scope clean (38 allowed paths), regression PASS 01-08, Delegate evidence staged as named reviewer artifacts, cold review 05-1 verified (hash match). AC-8 proven on Postgres; AC-9 proven at worker level. Usage weekly 37%.
2026-12-26 05:35 MST: checkpoint 04 (P2 integration) PROCEED, gate green in CI mode on `925f3e0` (1054 passed, 0 skipped), scope check live (23 allowed paths, 0 violations), regression runner PASS 01-03 run locally by the Delegate, cold review 04-1 verified (hash match, covered fix commits 174db01 and 925f3e0). Usage weekly 34%.
2026-12-26 04:05 MST: checkpoint 03 (P1 integration) PROCEED, gate green in CI mode on `9e4284f` (956 passed, 0 skipped), cold review 03-1 verified (hash match). Issue #51, draft PR #52. Usage weekly 33%.

2026-12-26 03:20 MST: checkpoint 02 (build gate) PROCEED, cold review 02-1 verified by the Envoy (hash match, 9-file prompt-folder diff). Challenger r2 had 2 blockers, fixed in rework. Usage weekly 32%. Build tail opening (issue, draft PR, prompt 01).

2026-12-26 02:30 MST: checkpoint 01 (design-model) PROCEED, cold review 01-2 verified by the Envoy (hash match). Challenger r1 had 2 blockers, fixed in rework. FR-11 drift reconciled with no fork. Usage weekly 32%. Operator pinged with OQ-1 (no plan owns the build stage) and the #35 owner question.

2026-12-26 01:35 MST: Envoy adopted, `3a` launched. Usage weekly 28%, no 5-hour window open.

### Earlier

2026-12-16 09:22 MST: `2d` merged (`ae3be48`) after the Envoy's second-pass cold Challenger PROCEED, paired with the green final gate on `eab8dd4`. G1 ran once on the operator's go and passed. Usage weekly 49%, 5-hour 27%. Follow-ups #31 to #47 filed.

2026-12-15 21:12 MST: parked at G1. Checkpoints 02 to 04 PROCEED; phases 1 and 2 built, CI `verify` green on `7770ca0` (812 passed). 5-hour usage 92%, weekly 45%, so the live job waits for the 5-hour reset (22:50 MST) as well as the operator's go.

2026-12-14 22:07 MST: paused at the checkpoint 02 boundary, 5-hour usage 83% (weekly 27%). Checkpoint 01 PROCEED; prompt folder built (Challenger r1 0 blockers, r2 1 blocker fixed). Cold review 02 not yet run. Operator notified.

2026-12-12 00:33 MST: `2b` merged (`3283459`) on the operator's go, after the Delegate's 05-1 PROCEED paired with the green final gate. Follow-ups #20 to #26 filed. 2b checkpoint history moved to the run card.

2026-12-07 11:55 pm MST: weekly 80%, session 62%. Run 2b paused at the checkpoint 04 boundary. Operator notified.

2026-12-07 03:15 MST: `2a` merged after the Envoy's second-pass cold review (PROCEED, paired with the green final gate on `545e7a8`). Usage weekly 32%, session 8%. Follow-ups #7 to #11 filed.

## Outstanding

- Open follow-ups: #7, #10, #11 (from `2a`); #9 and #20 to #26 (from `2b`); #31 to #47 (from `2d`). #9, #20, #21, #24, #25, #44 and #47 belong with plan 08 (`4b`); #40 and #46 with `3b`; the report gaps #31, #32 and #34 to #39 and #45 with `3b` or `4a` as each issue says (#33 closed by `3a`). From `3a`: #53 to #56, #58 and #59 (mostly `3b`); #57 is an operator decision. From `2c`: #64 to #71 and #73 (#69 with plan 08, `4b`); #72 is an operator decision. #35 moved to `3b` on 2026-12-26.
