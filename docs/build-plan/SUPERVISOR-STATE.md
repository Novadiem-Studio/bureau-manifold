# Supervisor Live State — Keep Under 120 Lines

Charter: `SUPERVISOR.md`. Plan index: `INDEX.md`.
When this file grows past ~120 lines, rotate older ticks into `HANDOFF.md`.

## Active Run

None. `3b` merged 2026-12-30 (`a1bc648`). Next is `4a`, not launched; it waits for the operator's go.

## Parallel Eval

None. Held-out replay trials wait until `4a` (`ops/replay.py`) lands and the operator explicitly opens eval token spend.

## Latest Tick

2026-12-30 9:18 pm MST: `3b` merged (`a1bc648`, PR #76) with a merge commit at `b261082`, after Envoy review 3 PROCEED (0 blockers). Envoy review 2 at `7b799b2` had been REVISE (B3 merge-parent re-land, B4 non-isolated bug-fix review patch); fixed, checkpoint 07 paired on `b261082`. PR marked ready and review summary posted by the Envoy per the operator. Follow-ups #77 and a comment on #54. Usage weekly 19%.
2026-12-29 MST: `3b` checkpoint 02 PROCEED on cold review 02-2 (hash match), after 02-1 REVISE aligned spec/plan to the 12-prompt folder (75f935e). Envoy checked the prompt-11 claim at `14bbf42`: exactly four test files define a `finish_spawn` fake, none assign one. Build started; next is checkpoint 03 (P1 integration).
2026-12-29 MST: `3b` checkpoint 03 (P1, prompts 01-05, 14 commits, head `7843a5b`) PROCEED on cold review 03-1 (hash match). CI verify and web green on the exact head; the P1 guard script was audited line by line against prompt 05. One pre-existing issue was carried for a follow-up issue at close-out: the cold-review `capture_diff` strict UTF-8 decode. Building P2 (prompts 06-09); next is checkpoint 04.
2026-12-29 MST: `3b` checkpoint 04 (P2, prompts 06-09, head `10efc9f`) PROCEED on cold review 04-1 (hash match). CI green; 9/9 run fixtures. The mid-build run-spec amendment (two pytest exit-4 not-red markers) only narrows the rule; Envoy confirmed plan 06 sets no exit-code rule, so there is no drift. Carried for the PR text: web console code-review now 400s at create (it failed later before); restart retry budgets lost (fails closed). Building P3 (prompts 10-12, #35 in C3b); next is checkpoint 05.
2026-12-29 11:53 pm MST: `3b` checkpoint 05 (P3, prompts 10-12, head `7664bad`) PROCEED on cold review 05-1 (hash match). Auto mode refused the Conductor posting its own review as accepted and readying its own PR #76, which is still a draft. The run is PARKED at 05 waiting on the operator ready decision; no agent routes around the block.
2026-12-30 ~2:40 pm MST: operator chose "Envoy readies after its own review". The Envoy whole-PR cold review at `7664bad` was REVISE with 2 blockers: B1 a coder `.gitattributes` can silently unflag the AC-10 content scan (no `--text`); B2 bureau-lite unit review records a coverage verdict without a lease re-check. Sent back to the run to fix; the PR stays a draft.
2026-12-29 14:10 MST: `3b` checkpoint 02 (build gate) raised: 12-prompt folder, Challenger r2 1 blocker fixed (spellwright-2 on opus), four prompt-over-spec divergences logged. Conductor's return reached the Envoy and was forwarded to the Delegate for the cold review.
2026-12-29 13:12 MST: operator answered checkpoint 01: OQ-1 = B (for `bureau-lite` only, the phase coverage check replaces the verdict-at-HEAD half of FR-7; one-sentence FR-7 amendment in `docs/spec.md`, made inside the run's diff), OQ-2 = `SUBSCRIPTION_HOSTS = {claude, openai}`. Relayed to the Delegate; C1c and C3a released.
2026-12-29 09:15 MST: `3b` held at checkpoint 01 (design-model). Cold review 01-1 ESCALATE on signal 3 (hash match): OQ-1 (how a `bureau-lite` run unlocks merge; option B amends ratified FR-7) and OQ-2 (whether `openai` counts as a subscription host). Chunks C1c and C3a held; the rest of the plan is ready. Operator asked.
2026-12-29 08:10 MST: Envoy adopted on the operator's go, `3b` launched. Usage weekly all models 75%, Fable 82%, no 5-hour window open; resets 13:00 MST today (weekly pauses waived until then).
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
