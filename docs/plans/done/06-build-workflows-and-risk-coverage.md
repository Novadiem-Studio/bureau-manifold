# Plan 06 — `bureau-lite` Risk-Surface Coverage, `bug-fix`, `code-review`, and Privacy/Token Guards

- **Campaign Run:** `3b`
- **Milestone / Criteria:** Milestone 3 (`AC-10`, `AC-11`)
- **Depends on:** `3a`
- **Primary Owner Domain:** Backend (`The Systemsmith`)

## 1. Objective
Complete the remaining three engineering workflows (`bureau-lite`, `bug-fix`, `code-review`), enforce per-commit `S1..S5` risk-surface scanning and phase-boundary coverage (`AC-10`), enforce the hard `projects.allow_third_party_review` gate in code before any non-subscription external reviewer call, and verify `< 10%` Conductor token share across multi-unit runs (`AC-11`).

## 2. Scope & Chunks
1. **C1 — `bureau-lite` Per-Commit Risk Scanner & Phase-Boundary Coverage (`Systemsmith`):**
   - Extend `src/bureau/rules/risk_surfaces.py` and `src/bureau/worker/workflows/bureau_lite.py` so every unit commit is scanned for `S1..S5` + project risk tags; only flagged units invoke Cold Challenger mid-phase, while phase-boundary integration gates verify 100% of commits since `base_sha` were scanned and every flagged commit has a passing `verdicts` row before advancing (*red if an `S1..S5`-flagged commit skips cold review*).
2. **C2 — `bug-fix` (Repro-First) & `code-review` (Read-Only Diff Audit) (`Systemsmith`):**
   - `bug-fix`: `Analizer` captures failing `repro` artifact (`artifact_versions.kind='repro'`) -> coder commits fix + regression test -> worker re-runs repro + project gates -> Cold Challenger reviews diff + red/green evidence.
   - `code-review`: captures target branch/PR diff without modifying worktree -> Cold Challenger `review_mode='code_review'` -> structured findings returned over MCP/REST.
3. **C3 — Hard `allow_third_party_review` Gate & Conductor Token-Share Guard (`Systemsmith`):**
   - Enforce in `GuaranteedSpawnRunner` / provider router that spawning any third-party/metered external host (`host='openrouter'`) when `project.allow_third_party_review is False` raises `InvalidRequestError` before any network call (`AC-11`).
   - Add deterministic run-accounting query computing `conductor_tokens / total_run_tokens` and regression test asserting Conductor share stays `< 10%` (`< 5%` target).

## 3. Acceptance & Exit Criteria
- `AC-10` and `AC-11` integration tests pass against Postgres 17 with explicit red/green mutation checks.
