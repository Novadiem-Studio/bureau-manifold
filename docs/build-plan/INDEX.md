# Build Plan Index — The Bureau: Manifold (2.0)

Update this table at the end of every run. Status values: `pending` · `next` · `in progress` · `done YYYY-MM-DD` · `blocked` (record reason in the run card).

## Product Runs

| Run | Title | Size | Workflow & Plan | Depends on | Owned Criteria | Status |
|---|---|---|---|---|---|---|
| `1` | Core Postgres 17 spine, clean-room stager, `build-review-cold` worker, bare-root MCP | M | Direct bootstrap + 3 cold Challenger rounds | — | `AC-1`, `AC-2`, `AC-3`, `AC-4` | **done 2026-12-06** — PR [#2](https://github.com/Novadiem-Studio/bureau-manifold/pull/2) merged (`4cee406`), Issue [#1](https://github.com/Novadiem-Studio/bureau-manifold/issues/1) closed |
| [`2a`](runs/2a-seams-interview-mcp.md) | Spec intake interviews (`interview_*`), warm `ExternalContextBridge`, and sandbox/credential seams | M (4 chunks) | `execute-plan` (`docs/plans/done/02-interview-and-external-bridge.md`) | `1` ✓ | `FR-11`, `FR-12`, intake half of `AC-5`, bridge/seam half of `AC-7` | **done 2026-12-07** — PR [#6](https://github.com/Novadiem-Studio/bureau-manifold/pull/6) merged (`926b9bb`), Issue [#5](https://github.com/Novadiem-Studio/bureau-manifold/issues/5) closed |
| [`2b`](runs/2b-webhook-ops-auth.md) | Idempotent chat webhook bridge, `health_probes` + host telemetry API, and `pyjwt` OAuth gate | M (3 chunks) | `execute-plan` (`docs/plans/done/03-webhook-ops-and-auth.md`) | `2a` ✓ | `AC-6`, backend half of `AC-7` | **done 2026-12-12** — PR [#15](https://github.com/Novadiem-Studio/bureau-manifold/pull/15) merged (`3283459`), Issue [#14](https://github.com/Novadiem-Studio/bureau-manifold/issues/14) closed |
| [`2d`](runs/2d-entrypoints-first-live-run.md) | Minimal authenticated loopback API entrypoint, drain-and-exit worker command, one operator-gated live `build-review-cold` job, SQL run report | S to M (2 chunks + live gate) | `execute-plan` (`docs/plans/done/09-entrypoints-and-first-live-run.md`) | `2b` ✓ | none new (live proof of `AC-3`, `AC-4`, `FR-2`) | **done 2026-12-16** — PR [#30](https://github.com/Novadiem-Studio/bureau-manifold/pull/30) merged (`ae3be48`), Issue [#29](https://github.com/Novadiem-Studio/bureau-manifold/issues/29) closed; first live job passed |
| [`3a`](runs/3a-planning-workflows-ast.md) | Narrowed stateless Conductor (`triage`/`adjudicate`/`converse`), Markdown AST preflight, `feature` + `execute-plan` | M (3 chunks) | `execute-plan` (`docs/plans/done/05-planning-workflows-and-ast-preflight.md`) | `2a` ✓ (default sequence after `2d`, before `2c`) | `FR-3`, `FR-4`, `AC-8`, `AC-9` | **done 2026-12-26** — PR [#52](https://github.com/Novadiem-Studio/bureau-manifold/pull/52) merged (`414631e`), Issue [#51](https://github.com/Novadiem-Studio/bureau-manifold/issues/51) closed |
| [`2c`](runs/2c-web-console-and-voice.md) | 4-Zone Next.js `16.4.6` Web Console, text + opt-in ElevenLabs Voice intake, written `spec v1` ratification UI | M (4 chunks) | `execute-plan` (`docs/plans/done/04-web-console-and-voice-intake.md`) | `2b` ✓ | `AC-5`, UI half of `AC-7` | **done 2026-12-29** — PR [#63](https://github.com/Novadiem-Studio/bureau-manifold/pull/63) merged (`0ba15db`), Issue [#62](https://github.com/Novadiem-Studio/bureau-manifold/issues/62) closed |
| [`3b`](runs/3b-build-workflows-surfaces.md) | `bureau-lite` `S1..S5` commit coverage, `bug-fix`, `code-review`, `allow_third_party_review` & `<10%` token guard | M (3 chunks) | `execute-plan` (`docs/plans/todo/06-build-workflows-and-risk-coverage.md`) | `3a` | `AC-10`, `AC-11` | pending |
| [`4a`](runs/4a-campaigns-and-replay.md) | Multi-run `campaign_scheduler.py` (`80%` quota pause) and `ops/replay.py` evaluation harness | M (2 chunks) | `execute-plan` (`docs/plans/todo/07-campaigns-scheduler-and-replay.md`) | `3b` | `AC-12`, `AC-13` | pending |
| [`4b`](runs/4b-packaging-and-cutover.md) | Production Docker Compose (`pgvector:pg17`), worker CLI, encrypted offsite backups + `[EXTERNAL-ACTION]` cutover | S (3 chunks) | `execute-plan` (`docs/plans/todo/08-production-packaging-and-cutover.md`) | `2c` + `2d` + `4a` | `AC-14` | pending (stops at dev-verified packaging; live cutover gated on operator) |

## Evaluation Gates (Do Not Launch Without Explicit Operator Spend Call)

| Gate | Scope | Base Marker | Status |
|---|---|---|---|
| `E1` | Held-out defect corpus replay via `ops/replay.py` (`AC-13`) comparing Folio 1.x vs Manifold 2.0 blocker recall and Conductor token share | Mark `eval_base` SHA on `4a` merge | parked (wait for `4a` + explicit operator spend authorization) |
