# Run 4b — Production Docker Compose (`pgvector:pg17`), worker CLI, encrypted offsite backups + `[EXTERNAL-ACTION]` cutover

Phase: Milestone 4 — Campaigns, Replay & Production Packaging
Status: pending
Size: S (3 chunks)
Depends on: 2c + 2d + 4a
Workflow & Plan: `execute-plan` on `docs/plans/todo/08-production-packaging-and-cutover.md`

## Why this run exists
Packages Manifold for self-hosted and dedicated Linux deployment (`Dockerfile`, `web/Dockerfile`, `deploy/compose.yaml` on `pgvector/pgvector:pg17` so it can run standalone or co-locate on a shared Postgres 17 cluster, `python -m bureau.worker.main`, nightly encrypted offsite backups + `restore-check.sh`), stopping cleanly at an `[EXTERNAL-ACTION]` gate before any live server provisioning or DNS cutover (`AC-14`).

## Scope — chunks C1–C3
- **C1** Extend the `2d` entrypoints for production: `src/bureau/worker/main.py` gains the long-running graceful `SIGTERM` loop + heartbeat file probe; `src/bureau/api/main.py` gains env wiring for the webhook secret, notifier (log redaction + overall timeout), external-context bridge (issue 9), Host allowlist and proxied non-loopback bind. Plus `Dockerfile`, `web/Dockerfile`, `deploy/compose.yaml` (`pgvector/pgvector:pg17`), and `.env.example` (invented example domains only).
- **C2** `deploy/backup/pg-backup.sh` (non-shrinking dump guard + encrypted archive upload) and `deploy/backup/restore-check.sh` (scratch-DB round-trip restore verification).
- **C3** `scripts/check_cleanroom.py` CI check + `deploy/README.md` reverse-proxy (`console.<domain>` and bare-root `mcp.<domain>`) cutover and rollback checklist.

## Acceptance criteria owned
`AC-14` (dev-verified packaging + backup/restore proof; live cutover gated on operator `[EXTERNAL-ACTION]`).

## Out of scope
Unattended cloud VPS purchasing, live DNS edits, or SSH changes to production servers (requires explicit operator execution/approval).

## Exit criteria
- Container build, `scripts/check_cleanroom.py`, and `restore-check.sh` round-trip Postgres 17 backup/restore pass in CI.
- Run parks/closes cleanly with the `[EXTERNAL-ACTION]` production cutover checklist ready for the operator.

## Run log
_(Populated by The Envoy and the run's Delegate at adoption and close-out.)_
