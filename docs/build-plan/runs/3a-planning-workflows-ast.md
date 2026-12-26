# Run 3a — Narrowed stateless Conductor (`triage`/`adjudicate`/`converse`), Markdown AST preflight, and `feature` + `execute-plan`

Phase: Milestone 3 — Full Engineering Workflows
Status: done (merged 2026-12-26)
Size: M (3 chunks)
Depends on: 2a (scheduled sequentially after 2d, before 2c, by default)
Workflow & Plan: `execute-plan` on `docs/plans/done/05-planning-workflows-and-ast-preflight.md`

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
- 2026-12-26 01:33 MST: launched by the Envoy as a Delegate subagent, RUN_DIR `.bureau/runs/20261226-3a-planning-workflows-ast/`, base `main@390a945`. Usage at launch: weekly 28%, no 5-hour window open.
- 2026-12-26 02:30 MST: checkpoint 01 (design model) PROCEED. Challenger r1 had 2 blockers, fixed by the Architect. The FR-11 drift (no interview on the direct path) was reconciled as D-1: the planning worker never opens a grill.
- 2026-12-26 03:20 MST: checkpoint 02 (build gate) PROCEED. Challenger r2 had 2 blockers, fixed in the prompt folder; D-15 (planning versions) added.
- 2026-12-26 04:05 MST: checkpoint 03 (P1, prompt 01) PROCEED on `9e4284f`, CI 956 passed.
- 2026-12-26 05:35 MST: checkpoint 04 (P2, prompts 02-03) PROCEED on `925f3e0`, CI 1054 passed. Scope check and regression runner live from this phase.
- 2026-12-26 09:55 MST: checkpoint 05 (P3, prompts 04-08) PROCEED on `dfc4038`, CI 1293 passed (1180 + 113 skipped without a database).
- 2026-12-26 10:06 MST: terminal gate on `ccdd5a0`: final gate green in CI mode, whole-PR cold review PROCEED, paired.
- 2026-12-26 10:16 MST: merged as `414631e` after the Envoy's second-pass Challenger PROCEED (0 blockers, 5 warnings), paired with the green final gate. Exit criteria met: AC-8 proven on Postgres (`tests/worker/test_planning_e2e.py`), AC-9 proven at unit and worker level. #33 closed (nullable `spawns.phase`). Follow-ups #53 to #59.
