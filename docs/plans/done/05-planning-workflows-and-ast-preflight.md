# Plan 05 — Narrowed Conductor Modes, Markdown AST Preflight, and Planning Workflows (`feature`, `execute-plan`)

- **Campaign Run:** `3a`
- **Milestone / Criteria:** Milestone 3 (`FR-3`, `FR-4`, `AC-8`, `AC-9`)
- **Depends on:** `2a`
- **Primary Owner Domain:** Backend (`The Systemsmith`)

## 1. Objective
Implement the three stateless, schema-validated Conductor LLM calls (`triage`, `adjudicate`, `converse`), the pure `markdown-it-py` AST preflight checker (`AC-9`), and the multi-round planning workflows (`feature` and `execute-plan`, `AC-8`) with immutable `v1 -> v2` `spec`/`plan`/`prompt` versioning and `design_model` / `grill` checkpoints.

## 2. Scope & Chunks
1. **C1 — Pure Markdown AST Preflight (`Systemsmith`):**
   - Pin `markdown-it-py` in `pyproject.toml` + `uv.lock` and implement `src/bureau/rules/ast_preflight.py` (pure functions, zero I/O) parsing `spec.md`, `plan.md`, and `prompt` artifacts into AST tokens to verify: (a) required headings exist, (b) every `AC-N` in `spec.md` is referenced by at least one plan unit and prompt, and (c) external/irreversible steps carry explicit `[EXTERNAL-ACTION]` gate markers (*red if an unmapped `AC-N` or ungated external action passes*).
2. **C2 — Stateless Narrowed Conductor (`triage`, `adjudicate`, `converse`) (`Systemsmith`):**
   - Add `src/bureau/rules/conductor_schemas.py` and `src/bureau/worker/conductor.py` executing bounded single-turn JSON-schema calls via `GuaranteedSpawnRunner` for:
     - `triage`: classify incoming brief into workflow + scope globs (`bureau.run_scope_paths`),
     - `adjudicate`: route Challenger findings to `fix`, `overrule` (with logged `overrule_reason`), or `fork` (`checkpoint_signals` `1..9`),
     - `converse`: answer operator chat questions or emit typed run commands without shell ceremonies.
3. **C3 — `feature` and `execute-plan` Phase Machines (`Systemsmith`):**
   - Extend `StepWorker` (`src/bureau/worker/workflows/planning.py`) to drive `Analizer -> Architect -> AST Preflight -> design_model checkpoint -> Cold Challenger (spec_plan) -> Spellwright -> Cold Challenger (prompts) -> build handoff`, saving every revision as a new `artifact_versions` row (`v1`, `v2`, ...) and preserving `artifact_diff` across rounds.

## 3. Acceptance & Exit Criteria
- `AC-8`: A Challenger-rejected `spec` or `plan` produces `version_no=2` while `version_no=1` remains byte-identical and diffable via `artifact_diff`.
- `AC-9`: `ast_preflight.py` deterministically rejects specs/plans/prompts missing `AC` coverage or `[EXTERNAL-ACTION]` markers without spending a Challenger spawn.
