# Run 3b — `bureau-lite` `S1..S5` commit coverage, `bug-fix`, `code-review`, `allow_third_party_review` & `<10%` token guard

Phase: Milestone 3 — Full Engineering Workflows
Status: done 2026-12-30
Size: M (3 chunks)
Depends on: 3a
Workflow & Plan: `execute-plan` on `docs/plans/done/06-build-workflows-and-risk-coverage.md`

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
- 2026-12-29 08:10 MST: launched by the Envoy as a Delegate subagent, RUN_DIR `.bureau/runs/20261229-3b-build-workflows-surfaces/`, base `main@14bbf42`. Usage at launch: weekly all models 75%, Fable 82%; weekly pauses waived until the 13:00 reset.
- 2026-12-29 09:15 MST: checkpoint 01 (design model) ESCALATE on cold review 01-1 (OQ-1, OQ-2). Operator answered at 13:12: OQ-1 = B (bureau-lite phase coverage replaces the verdict-at-HEAD half of FR-7; cost: the merged tree is not always the reviewed tree), OQ-2 = `SUBSCRIPTION_HOSTS = {claude, openai}`.
- 2026-12-29: checkpoint 02 (build gate, 12-prompt folder) PROCEED on 02-2 after 02-1 REVISE. Checkpoint 03 (P1, prompts 01-05) PROCEED on 03-1. Checkpoint 04 (P2, prompts 06-09) PROCEED on 04-1.
- 2026-12-29 11:53 pm MST: checkpoint 05 (P3, prompts 10-12, head `7664bad`) PROCEED on 05-1. Auto mode refused the Conductor marking its own PR ready with its own review as accepted; the run parked. Operator chose "the Envoy readies after its own review".
- 2026-12-30: Envoy review 1 at `7664bad` REVISE: B1 (scan reads honoured coder `.gitattributes`/config), B2 (bureau-lite verdict write without a lease re-check). Fixed; checkpoint 06 PROCEED on 06-1, paired on `7b799b2`.
- 2026-12-30: Envoy review 2 at `7b799b2` REVISE: B3 (a merge whose first parent is an old base ancestor re-landed removed code unflagged), B4 (bug-fix reviewer read a non-isolated patch). Fixed; checkpoint 07 PROCEED on 07-1, paired on `b261082`.
- 2026-12-30 9:18 pm MST: Envoy review 3 at `b261082` PROCEED, 0 blockers. PR #76 marked ready, review summary posted, CI green, pairing re-run, merged as `a1bc648` (merge commit). Follow-ups: #77, plus a comment on #54.
