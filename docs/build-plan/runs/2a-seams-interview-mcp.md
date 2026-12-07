# Run 2a — Spec intake interviews (`interview_*`), warm `ExternalContextBridge`, and sandbox/credential seams

Phase: Milestone 2 — Intake, External Bridge, Web Console & Ops
Status: next — unblocked
Size: M (4 chunks)
Depends on: 1 ✓ (`main` `4cee406`)
Workflow & Plan: `execute-plan` on `docs/plans/todo/02-interview-and-external-bridge.md`

## Why this run exists
Build sessions normally begin with a structured `/grill-me`-style interview that settles scope, risk surfaces, and 1:1 acceptance criteria before any build worker spawns. Implementing `interview_start`, `interview_answer`, and `interview_finish` once on the Postgres control plane lets direct Claude-via-MCP, Web Console text chat, and an opt-in ElevenLabs Voice Agent share the exact same state and mandatory written `spec v1` ratification gate, while `ExternalContextBridge` (for `Recallatron` / `Current` MCP cooperation) and `ExecutionSandbox` / `CredentialProvider` establish clean boundaries for self-hosting and future multi-tenancy.

## Scope — chunks C1–C4
- **C1** `Store` / `PostgresStore` CRUD for `bureau.run_decisions` + `create_interview_run` (`status='awaiting_human', phase='interview'`, `enqueue=False`), plus pure slot/spec rules in `src/bureau/rules/interview.py`.
- **C2** Warm-only `ExternalContextBridge` protocol + stateless Streamable HTTP MCP client (`src/bureau/providers/external_context.py`), structurally barred from `src/bureau/worker/stager.py` (`tests/test_layering.py`).
- **C3** Shared `src/bureau/services/interviews.py`, bare-root MCP tools (`interview_start`, `interview_answer`, `interview_finish`, updated `guide_get`), and FastAPI `/v1/interviews/*` routes enforcing mandatory written `spec v1` (`checkpoints.kind='grill'`) ratification before any `worker_jobs` row is enqueued.
- **C4** `ExecutionSandbox` (`src/bureau/worker/sandbox.py`, `LocalSubprocessSandbox`) and `CredentialProvider` (`src/bureau/providers/credentials.py`, `HostFileCredentialProvider`) seams wired into `StepWorker` / `ClaudeCliProvider`.

## Acceptance criteria owned
`FR-11`, `FR-12`, backend intake half of `AC-5`, and bridge/seam half of `AC-7`.

## Out of scope
Inbound/outbound chat webhooks, `health_probes` HTTP runner, `pyjwt` OAuth middleware (`2b`), and the Next.js `16.4.6` `web/` frontend (`2c`).

## Exit criteria
- Multi-turn `interview_start` -> `interview_answer` -> `interview_finish` over bare-root `POST /` writes `bureau.run_decisions` and `spec.md` `v1`, creates an open `grill` ratification checkpoint, and enqueues **zero** `worker_jobs` rows until `checkpoint_decide(..., "approve")` is called.
- AST/layering check proves `ExternalContextBridge` is unreachable from `stager.py`.
- `uv run ruff check .`, `uv run mypy src ops tests`, and `uv run pytest -v` pass on Postgres 17 CI.

## Run log
_(Populated by The Envoy and the run's Delegate at adoption and close-out.)_
