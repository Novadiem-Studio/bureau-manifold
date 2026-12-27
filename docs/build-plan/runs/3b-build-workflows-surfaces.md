# Run 3b — `bureau-lite` `S1..S5` commit coverage, `bug-fix`, `code-review`, `allow_third_party_review` & `<10%` token guard

Phase: Milestone 3 — Full Engineering Workflows
Status: pending
Size: M (3 chunks)
Depends on: 3a
Workflow & Plan: `execute-plan` on `docs/plans/todo/06-build-workflows-and-risk-coverage.md`

## Why this run exists
Completes all six engineering workflows (`bureau-lite`, `bug-fix`, `code-review`), enforces per-commit `S1..S5` risk-surface coverage at phase boundaries (`AC-10`), enforces the hard `projects.allow_third_party_review` gate in code, and verifies Conductor token share stays `< 10%` (`AC-11`).

## Scope — chunks C1–C3
- **C1** `bureau-lite` workflow (`src/bureau/worker/workflows/bureau_lite.py`) scanning every commit for `S1..S5` + project risk tags and refusing phase closeout if any commit went unscanned or any flagged commit lacks a passing cold verdict (`AC-10`).
- **C2** `bug-fix` (repro artifact capture -> fix + regression test -> repro re-verify -> cold diff review) and `code-review` (read-only target diff cold audit).
- **C3** Hard `allow_third_party_review` code gate in provider dispatch + Conductor token-share accounting assertion (`< 10%`, `AC-11`).

## Carried issues
- [#35](https://github.com/Novadiem-Studio/bureau-manifold/issues/35): store the provider's actual model id in `spawns.actual_model`, not the requested alias. Moved from `3a` on 2026-12-26 by the operator. It fits C3's token-share accounting, which needs to know which model really ran.

## Acceptance criteria owned
`AC-10` and `AC-11`.

## Out of scope
Multi-run campaign scheduler and held-out replay CLI (`4a`).

## Exit criteria
- `AC-10` test proves an unreviewed `S1..S5`-flagged commit blocks phase boundary closeout.
- `AC-11` test proves `host='openrouter'` raises `InvalidRequestError` when `allow_third_party_review=False` and Conductor token share stays `< 10%`.

## Run log
_(Populated by The Envoy and the run's Delegate at adoption and close-out.)_
