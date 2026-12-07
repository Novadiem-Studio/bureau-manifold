# Run 2a — Spec intake interviews (`interview_*`), warm `ExternalContextBridge`, and sandbox/credential seams

Phase: Milestone 2 — Intake, External Bridge, Web Console & Ops
Status: done 2026-12-07 — PR #6 merged (`926b9bb`)
Size: M (4 chunks)
Depends on: 1 ✓ (`main` `4cee406`)
Workflow & Plan: `execute-plan` on `docs/plans/done/02-interview-and-external-bridge.md`

## Why this run exists
A build session can optionally begin with a structured `/grill-me`-style interview that settles scope, risk surfaces, and 1:1 acceptance criteria before any build worker spawns; a job can also be handed over directly with `run_create`, which skips the interview and the `grill` gate. Implementing `interview_start`, `interview_answer`, and `interview_finish` once on the Postgres control plane lets direct Claude-via-MCP, Web Console text chat, and an opt-in ElevenLabs Voice Agent share the exact same state and, for interview-started runs, the mandatory written `spec v1` ratification gate, while `ExternalContextBridge` (for `Recallatron` / `Current` MCP cooperation) and `ExecutionSandbox` / `CredentialProvider` establish clean boundaries for self-hosting and future multi-tenancy.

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
- 2026-12-07 00:21 MST: Envoy adopted the series and spawned the run's Delegate as a subagent. Operator note: the spec intake interview is optional; `run_create` stays the direct path with no interview and no `grill` gate.
- Checkpoints: 01 (design) revise then proceed; 02 (build approval), 03 (Phase 1 gate) and 04 (final gate) proceed on first review. No forks or escalations.
- Terminal gate: PR #6 head `545e7a8`, CI `verify` green (182 tests on Postgres 17). Delegate cold review and the Envoy's fresh second-pass Challenger both PROCEED, each paired with the green final gate on that SHA.
- 2026-12-07 ~03:15 MST: merged with a merge commit (`926b9bb`); issue #5 closed.
- Follow-ups filed: #7 (finish/answer race), #8 (422 echoes input), #9 (bridge env wiring, https-only bearer), #10 (run commands during intake), #11 (guide marks external context as untrusted).
