# Run 3a — Narrowed stateless Conductor (`triage`/`adjudicate`/`converse`), Markdown AST preflight, and `feature` + `execute-plan`

Phase: Milestone 3 — Full Engineering Workflows
Status: pending
Size: M (3 chunks)
Depends on: 2a (scheduled sequentially after 2d, before 2c, by default)
Workflow & Plan: `execute-plan` on `docs/plans/todo/05-planning-workflows-and-ast-preflight.md`

## Why this run exists
Replaces v1's prose coordinator sessions with three bounded, JSON-schema-validated Conductor calls (`triage`, `adjudicate`, `converse`), deterministic `markdown-it-py` AST preflight checks (`AC-9`), and full multi-round `feature` and `execute-plan` workflows (`AC-8`) with immutable `v1 -> v2` artifact snapshots.

## Scope — chunks C1–C3
- **C1** Pin `markdown-it-py` and implement pure `src/bureau/rules/ast_preflight.py` verifying required sections, 1:1 `AC-N` coverage across spec/plan/prompts, and `[EXTERNAL-ACTION]` gate markers (`AC-9`).
- **C2** Stateless schema-validated Conductor adapter (`src/bureau/rules/conductor_schemas.py` + `src/bureau/worker/conductor.py`) for `triage`, `adjudicate`, and `converse` (`FR-3`).
- **C3** `feature` and `execute-plan` workflow runners (`src/bureau/worker/workflows/planning.py`) preserving immutable per-round `spec`, `plan`, and `prompt` versions (`AC-8`).

## Acceptance criteria owned
`FR-3`, `FR-4`, `AC-8`, and `AC-9`.

## Out of scope
`bureau-lite`, `bug-fix`, `code-review`, and `allow_third_party_review` enforcement (`3b`).

## Exit criteria
- `AC-8` integration test proves Challenger-bounced `spec`/`plan` creates `version_no=2` without mutating `version_no=1`.
- `AC-9` unit + worker tests prove unmapped `AC-N` or ungated external actions fail AST preflight before Challenger spawn.

## Run log
_(Populated by The Envoy and the run's Delegate at adoption and close-out.)_
