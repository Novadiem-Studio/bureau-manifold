# 04 — bureau-manifold: clean-room review of planning artifacts

Coder: The Systemsmith (model tier strong)
Execution-profile: role-default
Plan: `../05-planning-workflows-and-ast-preflight.md` §2 (workflows chunk, cold review), `docs/spec.md` FR-5. Analog to mirror: `stage_cold_packet` and `run_cold_diff_review` in `src/bureau/worker/stager.py`.
Acceptance: AC-12 (run-local).
Reviewability: risk-tagged path (`cleanroom-stager`). Additive changes in `src/bureau/worker/stager.py`, new `src/bureau/rules/planning_review.py`, two new tests. `src/bureau/rules/verdict.py` is not edited. Stop if the diff review's behaviour or prompt text would change.

Load `novadiem-engineering`, `AGENTS.md`, `project-context.md`. Stub providers only. No push.

Prerequisite (prompt 02): `SpawnSpec.phase` and `run_cold_diff_review(phase=)` exist.

## Do

1. New `src/bureau/rules/planning_review.py` (pure): `build_planning_review_prompt(review_mode, target_files, primary_name) -> str`, `review_mode` `"spec_plan"` or `"prompts"`.
   - Shared JSON rules, the same contract as `build_cold_review_prompt`: read `artifacts.sha256` and every listed file; return one JSON object with `diff_sha` = the SHA-256 of `primary_name` from `artifacts.sha256`, `artifacts_read` for the listed files only, `findings` (unique `code` matching `^[a-z0-9][a-z0-9_-]{0,62}$`, `severity` `blocker` or `warning`, `root_domain`, non-empty `anchor_path`, `anchor_quote`, `summary`), and `decision` (`BLOCKED` with any blocker, else `APPROVED_WITH_WARNINGS` with findings, else `APPROVED`).
   - `spec_plan` checks: every requirement maps to an acceptance criterion and each criterion is testable as written; the architecture produces exactly what each criterion asserts; counts, names and enums agree between spec and plan; null, empty and oversize inputs have a stated rule; deferred items are named; the design is the simplest that meets the requirements and stays in the existing stack; every external or irreversible step is marked `[EXTERNAL-ACTION]`. Allowed `root_domain`: `requirements`, `architecture`.
   - `prompts` checks: each prompt names its coder, files, scope and an exact green checkpoint; together the prompts cover every plan unit and every criterion; no prompt adds scope the plan lacks; external steps carry the marker; each prompt is buildable without reading the others. Allowed `root_domain`: `prompts`, `architecture`.
   - Severity rule, both modes: `blocker` when shipping the artifact as written would build the wrong thing, leave a criterion unmet or untestable, or run an unmarked external action; otherwise `warning`.
2. `src/bureau/worker/stager.py`, additions only:
   - `stage_cold_packet(inputs, *, stage_root=None, primary_name="diff.patch")`: refuse a packet missing `primary_name`; `StagedPacket.diff_sha` is the primary file's SHA-256. Default behaviour is unchanged.
   - New `run_cold_artifact_review(*, run_id, review_mode: Literal["spec_plan", "prompts"], inputs, primary_name, phase, spawn_runner, host, configured_model, actual_model, attempt_no=1, override_reason=None, stage_root=None) -> ColdReviewOutcome`. It stages with `primary_name`, prompts with `build_planning_review_prompt`, spawns `cold_reviewer` with `isolated=True`, `read_only=True`, `json_schema=COLD_VERDICT_JSON_SCHEMA`, `phase=phase`, then reuses `verify_staged_packet_unchanged`, the non-`complete` check, `parse_and_verify_cold_verdict(expected_diff_sha=packet.diff_sha)` and `cleanup_staged_packet`, as `run_cold_diff_review` does.
   - Do not edit `build_cold_review_prompt`. Add a short `shortcut:` comment: a verdict binds the primary artifact only; the others are identified by SHA-256 in the packet.
   - The stager must never accept or reach the external context bridge.
3. New `tests/worker/test_cold_artifact_review.py`: the `spec_plan` packet is exactly `spec.md`, `plan.md`, `task.md`, `artifacts.sha256`; the `prompts` packet exactly `prompts.md`, `spec.md`, `plan.md`, `artifacts.sha256`; a 1-byte post-stage edit and a symlink input raise `PacketIntegrityError`; manifest coverage is enforced; the spawn's prompt is the mode's brief; `build_cold_review_prompt` output for a `diff.patch` packet equals a literal copy of the text at `390a945`; `inspect.signature` shows `build_cold_review_prompt` unchanged and `run_cold_diff_review` unchanged apart from `phase`.
4. New `tests/rules/test_planning_review.py`: each brief contains its checks, the severity rule, its `root_domain` values and the primary file name; the two briefs differ from each other and from the diff prompt by more than the label.

Shared contract: prompt 07 calls `run_cold_artifact_review` with the signature above.

## Checkpoint (green before 05)

Seams under test: `run_cold_artifact_review` (packet contents, integrity failures, returned verdict) and `build_planning_review_prompt`. Load `docs/conventions/tdd-seams.md` and mutation-verify (for example: skip `verify_staged_packet_unchanged`).

```bash
uv run ruff check .
uv run mypy src ops tests
env -u BUREAU_TEST_ADMIN_DATABASE_URL -u CI uv run pytest -v -rs tests/worker/test_cold_stager.py tests/worker/test_cold_artifact_review.py tests/rules/test_planning_review.py tests/test_layering.py
BUREAU_TEST_ADMIN_DATABASE_URL="${ADMIN_DSN:?set ADMIN_DSN, see AGENTS.md § 5}" uv run pytest -v -rs tests/worker/test_cold_stager.py tests/worker/test_cold_artifact_review.py tests/rules/test_planning_review.py tests/test_layering.py
env -u BUREAU_TEST_ADMIN_DATABASE_URL -u CI uv run pytest -rs tests/api tests/services tests/repositories tests/schema tests/providers/test_spawn_accounting.py tests/worker/test_intake_guard_and_brief.py tests/worker/test_intake_guard_unit.py
BUREAU_TEST_ADMIN_DATABASE_URL="${ADMIN_DSN:?set ADMIN_DSN, see AGENTS.md § 5}" uv run pytest -rs tests/api tests/services tests/repositories tests/schema tests/providers/test_spawn_accounting.py tests/worker/test_intake_guard_and_brief.py tests/worker/test_intake_guard_unit.py
git diff --exit-code 390a945 -- tests/api/test_interviews_mcp.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/api/test_mcp_and_e2e_build_review_cold.py tests/services/test_interviews_service.py tests/services/test_intake_routing_unit.py tests/worker/test_intake_guard_unit.py tests/providers/test_spawn_accounting.py tests/test_layering.py tests/schema/test_schema_catalog.py tests/repositories/test_job_leases.py
test "$(git diff -U0 390a945 -- tests/worker/test_cold_stager.py | command grep -E '^[+-]' | command grep -vE '^(\+\+\+|---) ')" = "+        phase: str | None = None,"
```

`ADMIN_DSN` is the local admin DSN from `AGENTS.md` § 5. Without the variable: 0 failed, 0 errors, every skip reason is `Postgres 17 test server unavailable`. With it: 0 failed, 0 skipped. Both guard commands succeed; these runs cover the FR-11 guard tests, which stay green and unedited.

## Commit

Commit this prompt's work on the worktree branch. Do not push and do not open a pull request.
