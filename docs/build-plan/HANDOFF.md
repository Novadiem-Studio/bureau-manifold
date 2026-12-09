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
- **Active / next run:** **`2b`** (`runs/2b-webhook-ops-auth.md` -> `docs/plans/todo/03-webhook-ops-and-auth.md`). Not launched; the next Envoy adopts and launches it.
