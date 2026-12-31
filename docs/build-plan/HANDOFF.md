# Handoff

Cross-run baton for The Envoy. At adopt, read **only the last `##` section**.

## Standing Policy
- One product run at a time unless `INDEX.md` explicitly marks product parallelism (`2b || 3a` after `2a` merges, if quota `< 50%`; sequential `2a -> 2b -> 2d -> 3a -> 2c -> 3b -> 4a -> 4b` by default).
- Fresh Delegate and fresh Conductor per run; fresh cold Challenger at every PR gate paired with green GitHub Actions CI on the exact head SHA.
- Merge PRs strictly with `gh pr merge --merge` (merge commit, two parents). Never `--squash` or `--rebase`.
- Public-repo cleanroom: zero private hostnames, IPs, credentials, or session URLs in tracked files.

## Milestone 1 Baseline & Next Baton (`2a`)
- **Plan:** `docs/build-plan/INDEX.md`
- **Completed baseline:** Run `1` (Milestone 1 `AC-1..AC-4`: Postgres 17 schema, `ops.migrate`, `PostgresStore` `SKIP LOCKED` + lease heartbeat/fencing, `/tmp` `O_NOFOLLOW` clean-room stager, `GuaranteedSpawnRunner` `SIGTERM` accounting, `build-review-cold` `StepWorker`, bare-root `POST /` MCP + FastAPI `/v1/*`) merged on `main` (`4cee406`, PR `#2`, Issue `#1` closed, 16 pytest + `ruff` + `mypy --strict` green on CI).
- **Active / next run:** **`2a`** (`runs/2a-seams-interview-mcp.md` -> `docs/plans/done/02-interview-and-external-bridge.md`)
- **Adopted by:** Envoy session (bureau install), 2026-12-07 00:21 MST. Run `2a` Delegate spawned as a subagent.

## Run `2a` Close-out & Next Baton (`2b`)
- **Completed:** Run `2a` (`FR-11`, `FR-12`, intake half of `AC-5`, bridge/seam half of `AC-7`) merged on `main` (`926b9bb`, PR `#6`, Issue `#5` closed). CI `verify` green on head `545e7a8`: 182 tests on Postgres 17.
- **Gate record:** Delegate cold review PROCEED and the Envoy's fresh second-pass Challenger PROCEED, both paired by `terminal-pairing.sh` with the green final gate on `545e7a8`.
- **Standing rule from the operator:** the spec intake interview is optional. `run_create` must keep enqueuing directly with no interview and no `grill` gate; regression tests guard both paths.
- **Follow-ups filed:** #7 (finish/answer race), #8 (422 echoes input), #9 (bridge env wiring, https-only bearer; plan 08), #10 (run commands during intake), #11 (guide marks external context untrusted).
- **Repo housekeeping noted, not filed:** no `.coderabbit.yaml`; `ruff format` would reformat about 17 mostly pre-existing files.
- **Active / next run:** **`2b`** (`runs/2b-webhook-ops-auth.md` -> `docs/plans/done/03-webhook-ops-and-auth.md`). Not launched; the next Envoy adopts and launches it.

## Run `2b` Adoption
- **Adopted by:** Envoy session (bureau install), 2026-12-07 08:44 MST. Usage at adopt: weekly 36%, session 14% (under the 50% band, full speed).
- **Watch set:** product run `2b` only. Eval gate `E1` stays parked.
- **Carried into the `2b` Delegate brief:** the standing operator rule (intake interview optional; `run_create` enqueues directly, no `grill` gate); 2a lessons (create each spawn's context dir before the spawn, write `delegate-state.json` right after spawning the Conductor, integration results under `RUN_DIR/checkpoints/NN-gate-sources/`); follow-ups #7, #8, #10, #11 offered for folding where they fit plan 03; #9 stays with plan 08.

## Run `2b` Close-out & Next Baton (`2d`)
- **Completed:** Run `2b` (`AC-6`, backend half of `AC-7`) merged on `main` (`3283459`, PR `#15`, Issue `#14` closed). Final gate in CI mode green on `ebba56a` (732 passed, Postgres 17, self-hosted CI box); the follow-up commit `be7e280` (plan 03 moved to `done/`) also green.
- **Gate record:** Delegate cold reviews at every checkpoint, ending 05-1 PROCEED paired with the green final gate. Two escalations resolved on the way (01-1 operator design calls; 04-1 no canonical gate until bureau PR #171). No Envoy second-pass Challenger ran: the Envoy was not live at merge, and the operator merged on the Delegate's record.
- **Repo changes during the run:** CI moved to the self-hosted CI box (PR #19); fork-PR workflows from all outside contributors need approval. Campaign order changed by #16: `2d` now runs before `3a`, then `2c`.
- **Follow-ups filed:** #20 (production entrypoint wiring), #21 (Host allowlist), #22 (signed timestamp before retention), #23 (MCP auth discovery), #24 (keep webhook URLs out of the httpx2 log), #25 (overall request deadline), #26 (outbox for outbound cards). #7, #10, #11 still open; #9 stays with plan 08.
- **Not done:** regression fixtures from `2b` not promoted (no standing suite; absolute paths).
- **Active / next run:** **`2d`** (`runs/2d-entrypoints-first-live-run.md` -> `docs/plans/todo/09-entrypoints-and-first-live-run.md`). Not launched; the next Envoy adopts and launches it. Its live `build-review-cold` step is gated on the operator.

## Run `2d` Adoption
- **Adopted by:** Envoy session (bureau install), 2026-12-14 21:15 MST. Usage at adopt (the account the run spends): weekly 17%, 5-hour 25%, under the 50% band, full speed.
- **Watch set:** product run `2d` only. Eval gate `E1` stays parked.
- **Carried into the `2d` Delegate brief:** the standing operator rule (intake interview optional; `run_create` enqueues directly, no `grill` gate); lessons from 2a and 2b (create each spawn's context dir before the spawn, write `delegate-state.json` right after spawning the Conductor, integration results under `RUN_DIR/checkpoints/NN-gate-sources/`); G1 parks by write-and-stop for the operator's go; #9, #20, #21, #24 and #25 stay with plan 08 unless the run's cold review finds an open route (then the Host allowlist, #21, moves here per the run card).
- **Noted for the operator:** CI runs on the self-hosted CI box (PR #19), not on GitHub-hosted runners.

## Run `2d` Close-out & Next Baton (`3a`)
- **Completed:** Run `2d` (minimal loopback API entrypoint, drain-and-exit worker, `ops/dev_token.py`, `ops/first_live_check.py`, `ops/run_report.sql`, and the first live `build-review-cold` job) merged on `main` (`ae3be48`, PR `#30`, Issue `#29` closed) at 2026-12-16 09:22 MST. CI `verify` green on head `eab8dd4` (812 passed, the live test deselected).
- **Gate record:** Delegate cold reviews PROCEED at 01 to 04 and 06-2 (06-1 REVISE on scope, cleared without a new head). The Envoy's fresh second-pass Challenger (opus) PROCEED with 0 blockers and 5 warnings, and confirmed the route sweep: with the entrypoint, every route rejects a request without a bearer apart from the constant health response, so the Host allowlist stays in `4b`. `terminal-pairing.sh` paired it with the green final gate (exit 0).
- **Live proof:** G1 ran once on the operator's go against a throwaway private repository. 7 of 7 checks PASS, 3 spawns (one coder bounce), 39.4 s of spawn time. Figures are in the run card's Run log. This is the first real run recorded in Manifold's own database.
- **Usage pauses:** the 5-hour trigger paused the run once (83% at checkpoint 02). G1 waited for the 5-hour reset after the operator's go.
- **Follow-ups filed:** #31 to #44 by the run (report gaps, `step_once` window, store connect timeout, pool logging, shared store open, child-process env), #45 to #47 by the Envoy's second pass, and a note on #20.
- **Left for the operator:** whether to delete the throwaway private repository (kept). CI still runs on the self-hosted CI box although the repo is public; that is the operator's call. The repo has no `.coderabbit.yaml`.
- **Fable advisor trial:** configured through `2d`; review it at this close-out (the operator's call).
- **Active / next run:** **`3a`** (`runs/3a-planning-workflows-ast.md` -> `docs/plans/todo/05-planning-workflows-and-ast-preflight.md`). Not launched; the next Envoy adopts and launches it.

## Run `3a` Adoption
- **Adopted by:** Envoy session (bureau install), 2026-12-26 01:35 MST, after PR `#50` (in-memory CI Postgres) merged at `390a945`. Usage at adopt (the account the run spends): weekly 28%, no 5-hour window open, under the 50% band, full speed.
- **Watch set:** product run `3a` only. Eval gate `E1` stays parked.
- **Carried into the `3a` Delegate brief:** return to the Envoy at every checkpoint; write-and-stop gates, never pickers; public-repo cleanroom; lessons from 2a to 2d (create each spawn's context dir before the spawn, write `delegate-state.json` right after spawning the Conductor, integration results under `RUN_DIR/checkpoints/NN-gate-sources/`, post-merge gates use CI via `ci_covers_full_suite`); report-gap issues #31 to #39 and #45 come in only where the run card's scope touches them; terminal gate is PR ready + final gate green + final cold review, no merge (the Envoy merges).

## Run `3a` Close-out & Next Baton (`2c`)
- **Completed:** Run `3a` (Markdown AST preflight, stateless schema-validated Conductor with `triage` / `adjudicate` / `converse`, migration `0005` `spawns.phase`, and the `feature` + `execute-plan` planning workflows with immutable `v1 -> v2` versions) merged on `main` (`414631e`, PR `#52`, Issue `#51` closed) at 2026-12-26 10:16 MST. CI `verify` green on head `ccdd5a0` (1293 passed against Postgres 17).
- **Gate record:** Delegate cold reviews PROCEED at checkpoints 01 to 06, no revise rounds. Challenger blockers were caught and fixed at 01 and 02 only; every build review came back with warnings and no blockers. The Envoy's fresh second-pass Challenger (opus) PROCEED with 0 blockers and 5 warnings; `terminal-pairing.sh` paired it with the green final gate (exit 0). Before merge the Envoy corrected the PR body's Risks section: `run_create` already accepts `feature` and `execute-plan`, so the planning paths are live after merge.
- **Usage:** weekly 28% at launch, 37% at checkpoint 05. No 5-hour window opened; no pauses.
- **Follow-ups filed:** #53 (preflight skips text above the first heading), #54 (`shift_workflow` phase guard), #55 (negation window double negatives), #56 (complete the AC-9 note), #57 (operator: which plan builds the prompts a planning run approves, OQ-1), #58 (prove `claude_cli` schema output against the live CLI), #59 (carried hardening items). #33 closed. #35 left out with a comment recommending `3b`.
- **Lessons for the framework:**
  - After the Conductor's first hand-back, its CONDUCTOR-RETURNs reached the Envoy (or the Delegate by message), not the Delegate's tool result. The Envoy forwarded them. Brief the Delegate that this happens.
  - In `ci` gate mode, `integration-gate.sh` runs no local regression runner and `gate-output/` sits outside the reviewer's artifact manifest, so Delegate-run local evidence read as Conductor claims. Workaround from checkpoint 05 on: stage the Delegate's logs as named reviewer artifacts.
  - `state.json#scope.allowed_paths` was empty through P1, so the scope check passed vacuously. The Conductor now writes cumulative allowed paths per phase, and `RUN_DIR/regression/run.sh` runs the captured fixtures.
  - `delegate-state.json` was written late again (same as `2d`), and the first reviewer spawn at 01 was refused for a missing context dir.
- **Left for the operator:** OQ-1 (#57). (#35 moved to `3b` on 2026-12-26, the operator's decision; no longer open.) The Fable advisor trial (`advisorModel: fable` in the local settings) is still on; review it now. The throwaway private repository from `2d` and CI on the self-hosted box are unchanged.
- **Active / next run:** **`2c`** (`runs/2c-web-console-and-voice.md` -> `docs/plans/todo/04-web-console-and-voice-intake.md`). Not launched; the next Envoy adopts and launches it on the operator's go.

## Run `2c` Adoption
- **Adopted by:** Envoy session (bureau install), 2026-12-26 21:42 MST, on the operator's go of the same day. Usage at adopt: weekly 50%, no 5-hour window open, in the 50 to 80% band (run to the end).
- **Watch set:** product run `2c` only. Eval gate `E1` stays parked.
- **Pre-launch checks:** all seven frontend pins resolve on npm; local Node 24 and pnpm 9.15.9. The `/v1/*` routes cover the plan apart from a read-only routing-policy view for C4. Plan 08 serves `web/` from self-hosted Compose. The operator was asked about the routing route, the runner for the new `web` CI job, and the hosting flag, and the run holds at its build gate until they answer.
- **Carried into the `2c` Delegate brief:** the `3a` lessons (Conductor returns may reach the Envoy instead of the Delegate; context dir before each spawn; `delegate-state.json` right after the Conductor spawn; non-empty allowed paths from phase 1); bureau PR `#177` (`ci` gate mode runs the regression runner locally, and claimed protected-file checks must be marked `"guard": true`); a thin-client console with no Vercel-only features; ElevenLabs faked in tests with no live calls; the terminal gate is PR ready plus the final cold review, and the Envoy merges.

## Run `2c` Close-out & Next Baton (`3b`)
- **Completed:** Run `2c` (`AC-5`, UI half of `AC-7`: the four-zone Next.js `16.4.6` console in `web/` as a thin client over same-origin `/v1/*`, text intake and opt-in ElevenLabs voice intake that both land on the written `spec v1` ratification gate, the run workspace, the checkpoint inbox, ops probes, and the read-only `GET /v1/ops/routing` route behind the routing panel) merged on `main` (`0ba15db`, PR `#63`, Issue `#62` closed) at 2026-12-29 05:24 MST. CI on head `fe125b4`: `verify` 1297 passed against Postgres 17 (job unchanged), new `web` job on `ubuntu-latest` 217 tests passed plus lint, typecheck, build, the dev rewrite check and the start smoke.
- **Gate record:** Delegate cold reviews PROCEED at 01 (after 01-1 REVISE), 03, 04, 05, 06 and 07-2. Checkpoint 02 was a genuine fork the operator decided. The first whole-PR review (07-1) was discarded because it could not read the 14,440-line diff; 07-2 reviewed the production code (67 files) with the exclusions written into the packet. The Envoy's fresh second-pass Challenger (opus) read 33 production files and the AC tests: PROCEED, 0 blockers, 4 warnings (filed as #65, #67, #69, #70). `terminal-pairing.sh` paired the final gate and review on `fe125b4`.
- **Evidence that rests on a local run, not CI:** AC-29 (through the dev rewrite, no token gets 401 and a dev bearer gets 200) ran against a throwaway local Postgres 17; the log is in the run dir. AC-18 is proven in CI. The widget SRI hash came from one unpkg fetch; nothing called ElevenLabs.
- **CodeRabbit:** the app posts nothing on this repo, so `coderabbit-gate.sh` reports no review at merge. Like `2a` to `3a`, the run merged under the charter on its cold reviews and per-prompt CodeRabbit CLI passes. Decision filed as #71.
- **Usage:** weekly 50% at launch. Weekly Fable crossed 80% at checkpoint 03 (81%); the operator chose to run on before the Tuesday 1 pm reset. At merge: all models 75%, Fable 82%.
- **Follow-ups filed:** #64 (`serialize_artifact_diff` newline join, backend), #65 (token dialog not inert, Close does not stick), #66 (API-down error pile-up, one telemetry poll, shared error block), #67 (ref locks on dispatch and interview Save/Finish), #68 (audit polish M8-M10, L2-L5), #69 (Content-Security-Policy, plan 08 / `4b`), #70 (verify the voice call ends when the drawer closes; needs a live paid call), #71 (CodeRabbit on this repo), #72 (operator: confirm steps on accept and merge approve, would amend AC-10), #73 (console API gaps the run registered).
- **Lessons for the framework:**
  - An app restart killed the Delegate, Conductor and Architect mid-spec with no note; the stall went unseen for about 25 hours. On silence, read the run dir (`log.md` tail, SPAWN-EVENT lines), not the session state.
  - `delegate-state.json` was written late again (after the crash and resume), and the first ci-mode gate run failed because its `--out` dir did not exist yet.
  - A whole-PR cold review cannot read a diff this size in one context. Stage the production diff and name the exclusions up front, rather than discarding a review that ran out of room.
  - Conductor returns again reached the Envoy rather than the Delegate after the first hand-back; forwarding worked.
- **Left for the operator:** #72 (confirm steps), #71 (CodeRabbit), #70 (one live voice check, paid), OQ-1 (#57). The Fable advisor trial is still on. The throwaway private repository from `2d` and CI on the self-hosted box are unchanged.
- **Active / next run:** **`3b`** (`runs/3b-build-workflows-surfaces.md` -> `docs/plans/todo/06-build-workflows-and-risk-coverage.md`). Not launched; it waits for the operator's go.

## Run `3b` Adoption
- **Adopted by:** Envoy session (bureau install), 2026-12-29 08:10 MST, on the operator's go of the same day ("Launch 3b"). Usage at adopt: weekly all models 75%, Fable 82%, no 5-hour window open; the weekly meter resets 13:00 MST today and the operator waived weekly pauses until then.
- **Watch set:** product run `3b` only. Eval gate `E1` stays parked.
- **Scope carried into the Delegate brief:** plan 06 chunks C1 to C3, backend only, with #35 (store the provider's actual model id in `spawns.actual_model`) folded into C3 as the run card says. The other issues tagged for `3b` in STATE (#40, #46, #53 to #56, #58, #59) are not carried; if one turns out to be a prerequisite it goes to the build gate as an open question. The "AC-10" in #72 is the `2c` spec's own numbering, not campaign `AC-10`.
- **Constraints in the brief:** no paid or metered calls (no OpenRouter call, key read or balance read; the `AC-11` gate is proven on fixtures before any network); `web/` and both CI jobs untouched; public-repo cleanroom; write-and-stop gates with a return to the Envoy at every checkpoint and no outside messages from the run; the run does not merge.
- **Lessons carried:** `delegate-state.json` right after the Conductor spawn; context dir before each spawn; each gate's `--out` dir created before the gate runs; non-empty allowed paths from phase 1; `"guard": true` on claimed protected-file checks; for a big final diff, stage the production diff for the whole-PR cold review and name the exclusions up front.
- **Checkpoint 01 operator decisions (2026-12-29 13:12 MST):** OQ-1 = B. For `bureau-lite` runs only, the phase-boundary coverage check (every commit since `base_sha` scanned, every flagged commit with a passing cold verdict) replaces the verdict-at-HEAD half of FR-7; the run amends FR-7 in `docs/spec.md` by one sentence. The accepted cost: the merged tree is not always the reviewed tree. OQ-2 = `SUBSCRIPTION_HOSTS = {claude, openai}`; only metered hosts such as `openrouter` need `allow_third_party_review`.

## Run `3b` Close-out & Next Baton (`4a`)
- **Completed:** Run `3b` (`AC-10`, `AC-11`: `bureau-lite` with per-commit `S1..S5` and project risk-tag scanning and phase coverage, `bug-fix`, read-only `code-review`, the hard `allow_third_party_review` gate at the top of provider dispatch, Conductor token-share accounting, and #35 `spawns.actual_model`) merged on `main` (`a1bc648`, PR `#76`, Issues `#75` and `#35` closed) at 2026-12-30 9:18 pm MST with a merge commit at the reviewed head `b261082`. CI `verify` and `web` green on that head.
- **Gate record:** Delegate cold reviews PROCEED at 02 (after 02-1 REVISE), 03, 04, 05, 06 and 07. Checkpoint 01 escalated two genuine forks the operator decided (OQ-1 = B, amending FR-7 for `bureau-lite` in `docs/spec.md`; OQ-2 = `{claude, openai}`). The run's final gates 06 and 07 ran in CI mode and paired with their whole-PR reviews on the head. The run's own reviews passed every checkpoint, but the Envoy's three fresh whole-PR reviews found four blockers the run had not: B1 (the risk scan read through coder-controlled git attributes and config), B2 (a bureau-lite verdict write with no lease re-check), B3 (a merge whose first parent is an old base ancestor re-landed removed code unflagged), B4 (the bug-fix reviewer read a non-isolated patch). Each was fixed with a real-git regression test and a killing mutation; review 3 was PROCEED with 0 blockers.
- **Ready step:** auto mode refused the Conductor marking its own PR ready with its own review as accepted. No agent routed around it. The operator chose "the Envoy readies after its own review", and the Envoy marked PR #76 ready and posted its review summary once, after review 3.
- **Accepted cost (FR-7, OQ-1 = B):** for `bureau-lite`, the merged tree is not always the reviewed tree. Stated in the PR and in `docs/spec.md`.
- **Usage:** weekly all models 75% and Fable 82% at launch; the weekly meter reset on 2026-12-29 at 13:00. 19% weekly at merge. No paid or metered calls. Run accounting (exact): about 378.1M processed tokens, of which the Conductor 110.2M (29.1%), the Delegate 25.3M and 57 specialist spawns 242.7M. That share is the bureau run's own orchestration, not the product's `AC-11` measure.
- **Follow-ups filed:** #77 (run 3b carried hardening: non-isolated merge-bound `diff.patch` for bureau-lite and bug-fix, build-review-cold isolation and strict decode, lease gaps, retry budgets, failure-feedback tail, `repro` gate-name collision, pytest-only red rule, late MISSING_TARGET and the console 400, hardcoded conductor role, unit-only B3 refusal tests). Comment on #54: `shift_workflow` out of `bureau-lite` at merge approval is not refused.
- **Lessons for the framework:**
  - The run's own cold reviews passed four blockers that three fresh Envoy reviews caught. All four were silent wrong-result bugs in git reads and lease checks, the class the bureau exists for. Keep the Envoy's independent second pass on every build run, and give each pass its own staged diff rather than the run's artifact.
  - Fixing one isolation hole exposed more of the same shape (colour config, replace refs, grafts, then a merge's other parents, then a second reviewer's patch). When a fix closes one git-config vector, ask for every read path in one sweep.
  - Write `delegate-state.json` right after the spawn and create each gate's `--out` dir first: both held this run.
  - Conductor returns kept reaching the Envoy; forwarding verbatim worked.
- **Left for the operator:** #72, #71, #70, #57 (unchanged). The Fable advisor trial is still on.
- **Active / next run:** **`4a`** (`runs/4a-campaigns-and-replay.md` -> `docs/plans/todo/07-campaigns-scheduler-and-replay.md`). Not launched; it waits for the operator's go.
