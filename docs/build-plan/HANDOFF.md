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
