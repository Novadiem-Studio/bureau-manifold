# Plan 02 — Spec Intake Interviews (`interview_*`), External Memory Bridge, and Sandbox Seams

- **Campaign Run:** `2a`
- **Milestone / Criteria:** Milestone 2 (`FR-11`, `FR-12`, intake half of `AC-5`, bridge/seam half of `AC-7`)
- **Depends on:** Milestone 1 (`4cee406`)
- **Primary Owner Domain:** Backend (`The Systemsmith`)

## 1. Objective
Add the Postgres-backed Spec Intake Interview state machine (`interview_start`, `interview_answer`, `interview_finish`) over bare-root MCP and FastAPI `/v1/interviews/*`, wire the optional warm-only `ExternalContextBridge` (MCP client adapter for external memory/work systems such as `Recallatron` and `Current`), and extract `ExecutionSandbox` + `CredentialProvider` protocols in `src/bureau/worker/` so self-hosted runs and future multi-tenant container sandboxes share one worker engine.

## 2. Scope & Chunks
1. **C1 — Repository & Rules for `run_decisions` and Interview State (`Systemsmith`):**
   - Extend `Store` (`protocols.py`) and `PostgresStore` (`postgres.py`) with `upsert_run_decision`, `list_run_decisions`, and `create_interview_run` (`status='awaiting_human', phase='interview'`, `enqueue=False` so zero `worker_jobs` rows or processes spawn during intake).
   - Add `src/bureau/rules/interview.py` defining canonical required spec slots (`outcome`, `scope`, `non_goals`, `risk_surfaces`, `acceptance_criteria`), slot completion validation, and deterministic `spec.md` (`v1`) rendering/validation.
2. **C2 — Warm-Only `ExternalContextBridge` (`Systemsmith`):**
   - Add `src/bureau/providers/external_context.py` defining `ExternalContextBridge` protocol (`fetch_project_context`, `publish_promoted_lesson`, `sync_work_item_status`) + `McpExternalContextBridge` (stateless Streamable HTTP JSON-RPC client configured via env URL/token, no-op when unconfigured).
   - Enforce structurally in `tests/test_layering.py` and `tests/worker/test_cold_stager.py` that `stager.py` never imports or receives `ExternalContextBridge` (`AC-7` red check).
3. **C3 — `interview_start`, `interview_answer`, `interview_finish` on Bare-Root MCP & REST (`Systemsmith`):**
   - Add shared service functions in `src/bureau/services/interviews.py` and expose object-first MCP tools (`interview_start`, `interview_answer`, `interview_finish`) + `/v1/interviews/*` REST endpoints + updated `guide_get` topic `"interviews"`.
   - Enforce mandatory written `spec v1` ratification: `interview_finish` saves `artifact_versions(kind='spec', name='spec.md', version_no=1)` and **always** creates an open `checkpoints(kind='grill')` ratification checkpoint (`approve` / `revise`) with `enqueue=False`; only `checkpoint_decide(checkpoint_id, decision='approve')` transitions the run into worker execution.
4. **C4 — `ExecutionSandbox` & `CredentialProvider` Seams (`Systemsmith`):**
   - Extract `src/bureau/worker/sandbox.py` (`ExecutionSandbox` protocol + `LocalSubprocessSandbox` wrapping `git_ops.run_gate_command` and `ClaudeCliProvider` execution) and `src/bureau/providers/credentials.py` (`CredentialProvider` protocol + `HostFileCredentialProvider`).

## 3. Acceptance & Exit Criteria
- Calling `interview_start` -> `interview_answer` (across multiple turns) -> `interview_finish` over bare-root `POST /` persists all `bureau.run_decisions`, writes `spec.md` `v1`, and leaves **zero** `pending`/`leased` rows in `bureau.worker_jobs` until the `grill` ratification checkpoint is approved (*red if `interview_finish` enqueues a build job directly*).
- `ExternalContextBridge` enriches `interview_start` context when configured and is proven unreachable from `stager.py`.
- `uv run ruff check .`, `uv run mypy src ops tests`, and `uv run pytest -v` pass 100% on Postgres 17.
