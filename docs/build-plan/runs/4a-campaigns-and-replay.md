# Run 4a — Multi-run `campaign_scheduler.py` (`80%` quota pause) and `ops/replay.py` evaluation harness

Phase: Milestone 4 — Campaigns, Replay & Production Packaging
Status: pending
Size: M (2 chunks)
Depends on: 3b
Workflow & Plan: `execute-plan` on `docs/plans/todo/07-campaigns-scheduler-and-replay.md`

## Why this run exists
Brings Envoy-style multi-run campaign scheduling natively into Manifold's Postgres control plane (`campaign_create`, `campaign_get`, `campaign_scheduler.py` with `quota_pause_pct` 80% stop, `AC-12`), builds the held-out defect replay CLI (`ops/replay.py`, `AC-13`), and wires closeout lesson promotion into `bureau.lessons` + optional `ExternalContextBridge`.

## Scope — chunks C1–C2
- **C1** `bureau.campaigns` / `campaign_runs` / `campaign_dependencies` repository methods, `campaign_create` + `campaign_get` MCP & REST endpoints, pure DAG + quota rules (`src/bureau/rules/campaigns.py`), and `src/bureau/worker/campaign_scheduler.py` (`AC-12`).
- **C2** `ops/replay.py` offline evaluation harness over external held-out packet directories (`AC-13`) + closeout lesson promotion (`bureau.lessons` -> `ExternalContextBridge.publish_promoted_lesson`).

## Acceptance criteria owned
`AC-12` and `AC-13`.

## Out of scope
Container packaging, offsite backup scripts, and production server cutover (`4b`).

## Exit criteria
- `AC-12` test proves DAG dependency ordering and automatic campaign pause at `>= 80%` quota usage.
- `AC-13` test proves `ops/replay.py` runs end-to-end on synthetic fixtures and outputs blocker-recall + token scorecards.
- On merge of `4a`, The Envoy records `eval_base` = merge SHA on gate `E1` in `INDEX.md` (without launching `E1`).

## Run log
_(Populated by The Envoy and the run's Delegate at adoption and close-out.)_
