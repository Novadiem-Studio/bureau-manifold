# Plan 08 — Production Packaging, Encrypted Offsite Backups, and Gated Linux Cutover

- **Campaign Run:** `4b`
- **Milestone / Criteria:** Milestone 4 (`AC-14`)
- **Depends on:** `2c`, `2d` and `4a`
- **Primary Owner Domain:** Ops / Infrastructure (`The Mechanic`)

## 1. Objective
Package The Bureau: Manifold (2.0) for self-hosted and dedicated Linux server deployment (`Dockerfile`, `deploy/compose.yaml` using `pgvector/pgvector:pg17` so it can run standalone or co-locate cleanly on a shared Postgres 17 cluster, worker entrypoint `python -m bureau.worker.main`, nightly encrypted offsite backup + `restore-check.sh`), stopping at an explicit `[EXTERNAL-ACTION]` operator gate before touching any live server or DNS.

## 2. Scope & Chunks
1. **C1 — Unified Backend Image, Worker CLI Loop & Compose Templates (`Mechanic`):**
   - Extend the entrypoints added by plan 09: give `src/bureau/worker/main.py` a graceful `SIGTERM`-aware polling/listen loop with heartbeat file probe for container healthchecks, and give `src/bureau/api/main.py` the remaining production env wiring (webhook secret, notifier with log redaction and an overall timeout, external-context bridge per issue 9, Host allowlist, proxied bind).
   - Add root `Dockerfile`, `web/Dockerfile`, `deploy/compose.yaml` (`pgvector/pgvector:pg17`, `api`, `worker`, `web`, named `0700` data/worktree volumes, healthchecks), and `.env.example` using invented placeholder hostnames (`console.example.test`, `mcp.example.test`).
2. **C2 — Nightly Encrypted Offsite Backup & Scratch Restore Verification (`Mechanic`):**
   - Add `deploy/backup/pg-backup.sh` and `deploy/backup/restore-check.sh` (dumps `bureau` database + roles manifest, verifies non-shrinking dump size, encrypts archive with `age` / AES-256-GCM before S3/R2 upload when configured, and proves round-trip restore into a throwaway database).
3. **C3 — Deployment Safety Check & `[EXTERNAL-ACTION]` Cutover Runbook (`Mechanic`):**
   - Add `scripts/check_cleanroom.py` to CI (verifying zero real credentials, private IPs, or non-example domains exist in `deploy/`) and `deploy/README.md` documenting reverse-proxy routing (`console.<domain>` -> `web` + `/v1/*`, bare-root `mcp.<domain>` -> `api` `/`), TLS verification, and rollback.
   - **Hard Gate (`[EXTERNAL-ACTION]`):** Do NOT provision cloud servers, edit live DNS, or SSH to production hosts inside the automated build run; stop at dev-verified `compose` + `restore-check.sh` pass and hand off the cutover checklist to the operator.

## 3. Acceptance & Exit Criteria
- Container image builds cleanly, `restore-check.sh` passes round-trip backup + restore against Postgres 17 in CI, and zero live infrastructure is mutated without operator execution.
