# 03 — bureau-manifold: Conductor schemas and adapter

Coder: The Systemsmith (model tier strong)
Execution-profile: role-default
Plan: `../05-planning-workflows-and-ast-preflight.md` §2 (narrowed Conductor modes), `docs/spec.md` FR-3. Analogs to mirror: `src/bureau/rules/verdict.py` (schema string, strict frozen model, fence stripping, parser) and `run_cold_diff_review` (one spawn through `GuaranteedSpawnRunner`).
Acceptance: AC-5, AC-6; the parser-raises part of AC-18 (run-local).
Reviewability: `src/bureau/exceptions.py`, new `src/bureau/rules/conductor_schemas.py`, new `src/bureau/worker/conductor.py`, one `README.md` bullet, two new tests. No driver, no retry loop, no wiring into `src/bureau/worker/runner.py`; stop if you need one.

Load `novadiem-engineering`, `AGENTS.md`, `project-context.md`. Stub providers only; never the real CLI. No push.

Prerequisite (prompt 02): `SpawnSpec.phase` exists.

## Do

1. `src/bureau/exceptions.py`: add `ConductorOutputError(BureauError)` and `ProducerOutputError(BureauError)`, each with its own `code`.
2. New `src/bureau/rules/conductor_schemas.py` (pure). Strict frozen pydantic models (`extra="forbid"`), one JSON schema string per mode that agrees with its model on required keys and enums, and parsers that raise `ConductorOutputError` on any failure. Strip an optional JSON code fence as `verdict.py` does.
   - `TriageReply`: `workflow` (`"feature"` or `"execute-plan"`), `scope_globs` (list of strings). `TRIAGE_JSON_SCHEMA`, `parse_triage(raw)`. Zero globs is valid. Reject more than 50, any glob over 200 characters, blank, absolute, or containing `..`.
   - `FindingRoute`: `code`, `route` (`"fix"`, `"overrule"`, `"fork"`), `overrule_reason` (string or null), `signals` (list of int). `AdjudicateReply`: `routes`. `ADJUDICATE_JSON_SCHEMA`, `parse_adjudication(raw, blocker_codes)`. Every code in `blocker_codes` is routed exactly once and no other code appears. `overrule` needs a non-blank reason; `fork` needs at least one signal; any signal outside 1..9 is rejected.
   - `ConverseReply`: `answer` (string or null), `command` (`"pause"`, `"resume"`, `"cancel"`, `"set_full_tilt"`, `"shift_workflow"`, or null), `argument` (string or null). Exactly one of `answer` and `command` is non-null. `CONVERSE_JSON_SCHEMA`, `parse_converse(raw)`.
   - `ESCALATION_SIGNALS`, labels given to the model: 1 blocker fix looks wrong or thin; 2 scope change with material cost; 3 two valid designs, the tradeoff is the operator's; 4 touches a system marked sensitive; 5 production or externally visible action; 6 destructive, access, billing or security risk; 7 unresolved blocker or exhausted revision cap; 8 unexpected scope expansion; 9 spec-compliant but over-engineered path.
3. New `src/bureau/worker/conductor.py`: `Conductor(spawn_runner, store, stage_root)` with
   - `triage(run, brief) -> TriageReply`
   - `adjudicate(run, review_mode, findings: Sequence[FindingRecord]) -> AdjudicateReply` (blocker codes come from the findings)
   - `converse(run, message, run_summary) -> ConverseReply` (returns the command; never executes it)

   Each call: `resolve_role_model(store.get_routing_snapshot(), runtime=run.runtime, role="conductor")`; a `TemporaryDirectory` under `stage_root`, checked with `assert_outside_git_trees` from `bureau.worker.stager`; exactly one `spawn_runner.execute(SpawnSpec(...))` with `role="conductor"`, `host=run.runtime`, the resolved models and `override_reason`, `attempt_no=1`, `phase=run.phase`, `cwd` the temp dir, `isolated=True`, `read_only=True`, the mode's `json_schema`, `timeout_seconds=180`. A spawn status other than `complete` raises `BureauError`. Then the pure parser. The prompt names the mode, the allowed outputs and, for adjudicate, the signal labels and the findings (code, severity, root domain, anchor, summary).

   From `bureau.providers` import only `bureau.providers.base`. Do not import `subprocess`.
4. `README.md`: the "Stateless Conductor judgment" bullet names `src/bureau/worker/conductor.py` instead of `src/bureau/services/`.
5. New `tests/rules/test_conductor_schemas.py`: schema and model agree for each mode; each of these raises `ConductorOutputError`: malformed JSON, an extra key, a missed blocker code, a repeated one, `overrule` without reason, `fork` without signals, a signal outside 1..9, an absolute glob, a glob with `..`.
6. New `tests/worker/test_conductor_unit.py`: a recording stub provider plus an in-memory spawn store (pattern of `_InMemorySpawnStore` in `tests/worker/test_cold_stager.py`; write your own, do not edit that file). Per mode: exactly one `conductor` spawn, the flags, a non-null schema, a cwd outside any Git tree, the row closed. A non-`complete` status raises; a malformed reply raises `ConductorOutputError` (the retry loop belongs to the driver). An AST test walks every `Import` / `ImportFrom` in `conductor.py` and fails on `subprocess` or on anything equal to or under `bureau.providers` other than `bureau.providers.base`, including `from bureau.providers import <not base>`.

Shared contract: prompts 06 and 07 call `Conductor.triage` and `Conductor.adjudicate` and read `TriageReply.workflow`, `TriageReply.scope_globs` and `AdjudicateReply.routes`.

## Checkpoint (green before 04)

Seams under test: the three `parse_*` functions and the three `Conductor` methods (spawn flags and typed result). Load `docs/conventions/tdd-seams.md` and mutation-verify (for example: set `isolated=False`, or accept a repeated code).

```bash
uv run ruff check .
uv run mypy src ops tests
uv run pytest -v -rs tests/rules/test_conductor_schemas.py tests/worker/test_conductor_unit.py tests/test_layering.py
```

These files use no database: 0 failed, 0 skipped, with or without `BUREAU_TEST_ADMIN_DATABASE_URL`.

**Integration gate P2** (last prompt of the phase). `ADMIN_DSN` is the local admin DSN from `AGENTS.md` § 5.

```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
env -u BUREAU_TEST_ADMIN_DATABASE_URL -u CI uv run pytest -v -rs
BUREAU_TEST_ADMIN_DATABASE_URL="${ADMIN_DSN:?set ADMIN_DSN, see AGENTS.md § 5}" uv run pytest -v -rs
git diff --exit-code 390a945 -- tests/api/test_interviews_mcp.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/api/test_mcp_and_e2e_build_review_cold.py tests/services/test_interviews_service.py tests/services/test_intake_routing_unit.py tests/worker/test_intake_guard_unit.py tests/providers/test_spawn_accounting.py tests/test_layering.py tests/schema/test_schema_catalog.py tests/repositories/test_job_leases.py
test "$(git diff -U0 390a945 -- tests/worker/test_cold_stager.py | command grep -E '^[+-]' | command grep -vE '^(\+\+\+|---) ')" = "+        phase: str | None = None,"
```

Without the variable: 0 failed, every skip reason is `Postgres 17 test server unavailable`. With it: 0 failed, 0 skipped, 1 deselected. Both guard commands succeed, and the FR-11 tests listed in `00-index.md` "Guard tests" are green.

## Commit

Commit this prompt's work on the worktree branch. Do not push and do not open a pull request.
