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
- **Left for the operator:** OQ-1 (#57) and the #35 owner. The Fable advisor trial (`advisorModel: fable` in the local settings) is still on; review it now. The throwaway private repository from `2d` and CI on the self-hosted box are unchanged.
- **Active / next run:** **`2c`** (`runs/2c-web-console-and-voice.md` -> `docs/plans/todo/04-web-console-and-voice-intake.md`). Not launched; the next Envoy adopts and launches it on the operator's go.
