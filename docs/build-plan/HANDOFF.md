# Handoff

Cross-run baton for The Envoy. At adopt, read **only the last `##` section**.

## Standing Policy
- One product run at a time unless `INDEX.md` explicitly marks product parallelism (`2b || 3a` after `2a` merges, if quota `< 50%`; sequential `2a -> 2b -> 2c -> 3a -> 3b -> 4a -> 4b` by default).
- Fresh Delegate and fresh Conductor per run; fresh cold Challenger at every PR gate paired with green GitHub Actions CI on the exact head SHA.
- Merge PRs strictly with `gh pr merge --merge` (merge commit, two parents). Never `--squash` or `--rebase`.
- Public-repo cleanroom: zero private hostnames, IPs, credentials, or session URLs in tracked files.

## Milestone 1 Baseline & Next Baton (`2a`)
- **Plan:** `docs/build-plan/INDEX.md`
- **Completed baseline:** Run `1` (Milestone 1 `AC-1..AC-4`: Postgres 17 schema, `ops.migrate`, `PostgresStore` `SKIP LOCKED` + lease heartbeat/fencing, `/tmp` `O_NOFOLLOW` clean-room stager, `GuaranteedSpawnRunner` `SIGTERM` accounting, `build-review-cold` `StepWorker`, bare-root `POST /` MCP + FastAPI `/v1/*`) merged on `main` (`4cee406`, PR `#2`, Issue `#1` closed, 16 pytest + `ruff` + `mypy --strict` green on CI).
- **Active / next run:** **`2a`** (`runs/2a-seams-interview-mcp.md` -> `docs/plans/todo/02-interview-and-external-bridge.md`)
- **Adopted by:** _(awaiting Envoy adoption)_
