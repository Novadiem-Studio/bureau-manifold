# 01 — bureau-manifold: pure per-commit risk scan and phase coverage rules (C1a-1)

Coder: The Systemsmith (model tier strong)
Execution-profile: role-default
Plan: `../06-build-workflows-and-risk-coverage.md` §2 C1; the run's `plan.md` Phase P1, C1a (split C1a-1); requirements and decisions in the run's `spec.md` (`plan.md` and `spec.md` are handed to you with this prompt and are not in the repository). Analog to mirror: `rules/ast_preflight.py` and `rules/pairing.py`.
Reviewability: `src/bureau/rules/risk_surfaces.py`, new `src/bureau/rules/coverage.py`, two rule test files. No I/O, no lockfile. Stop if anything needs a store, git or a migration.

Load `novadiem-engineering`, `AGENTS.md` and `project-context.md`. Work from the root of the run's worktree (base `14bbf42`). Line numbers below are as of `14bbf42`; earlier prompts move them, so find the symbol.

## Context

`rules/risk_surfaces.py` has only `classify_risk_surfaces(changed_paths, diff_text)` over one whole diff. This prompt adds the pure half of per-commit coverage. Prompt 02 (storage, git), 04 and 05 (the `bureau-lite` driver) consume these names, so keep the signatures exactly as `spec.md` "System components" gives them. `CommitScan` does not exist until prompt 02: `check_phase_coverage` must accept scans structurally (a small Protocol with `commit_sha` and `flagged` in `coverage.py`), which `CommitScan` will satisfy. Analogs: `rules/ast_preflight.py` (markdown-it token walk), `rules/pairing.py` (pure rule raising `GatePairingError`).

## Binding rules (no exceptions)

- **No paid or metered calls of any kind.** No OpenRouter call, key read or balance read. No ElevenLabs. No live provider call and no real `claude` CLI, in tests or by hand. Every spawn in tests goes through `GuaranteedSpawnRunner` wrapping a stub `RuntimeProvider` that fails the test if it is touched where no spawn is expected. Read no key file or credential.
- **Public-repo cleanroom.** Tracked files and commit messages carry no personal machine paths, emails (the commit trailer's no-reply address is the only one), internal hostnames, private IPs or Claude web-app links. Invented fixtures only (`acme-org/atlas-service`, `worker@bureau.invalid`, `model-alpha-7`).
- **Layering.** `tests/test_layering.py` stays green and unedited: `src/bureau/rules/` is pure (no psycopg, subprocess, socket, http, mcp, fastapi); only `src/bureau/repositories/` imports psycopg or holds SQL.
- **Database.** Forward-only numbered migrations; never edit `0001`..`0005`. No SQL functions, triggers, procedures, views or `DO` blocks; `bigint generated always as identity` keys; no json/jsonb.
- **Never edit** `web/`, `.github/`, `docs/build-plan/`, `ops/`, `pyproject.toml`, `uv.lock`, `AGENTS.md`, `project-context.md`. No new dependency, MCP tool or REST route. No test is skipped, weakened or deleted beyond what this prompt names.
- **No delivery.** Commit on the run branch in the run worktree only. Never push; never open, ready or merge a pull request. The Conductor owns delivery and the Envoy merges.

## Do

1. `rules/risk_surfaces.py`, additive only; do not edit `classify_risk_surfaces` or its regexes: `RiskTag(id, paths)`, `RISK_TAGS_PATH`, `RISK_TAGS_INFO`, `MAX_RISK_TAGS_BYTES`, `MAX_RISK_TAGS`, `MAX_TAG_PATHS`, `parse_risk_tags`, `match_risk_tags` (`fnmatch.fnmatchcase`), `CommitRisk(commit_sha, surfaces, risk_tags)` with `flagged`, `scan_commit`. Parse with `MarkdownIt("commonmark")`, taking `fence` tokens whose stripped `info` equals `json risk_tags`. All refusals are `InvalidRequestError`. Outputs are sorted.
2. New `rules/coverage.py`: `ReviewEvidence`, `covered_commits`, `CoverageReport`, `check_phase_coverage`, `assert_phase_coverage` (`GatePairingError`, fixed message: counts plus at most five 8-char SHAs), `next_review_window` (spec AC-4, AC-5, D-4). Import `PASSING_DECISIONS` from `rules/pairing.py`; do not copy it.
3. `tests/rules/test_risk_scan.py` (spec AC-1 every refusal listed, AC-2). It includes `test_tag_only_commit_is_flagged` with exactly the AC-2 fixture: tag `atlas-reports` on `src/atlas/reports/**`, path `src/atlas/reports/summary.py`, diff text `+def total(rows):\n+    return len(rows)\n`; assert `classify_risk_surfaces(...) == ()` first, then the tag flag.
4. `tests/rules/test_phase_coverage.py` (AC-4, AC-5), including `test_unscanned_commit_reported`, `test_blocked_verdict_does_not_cover`, `test_range_includes_head_commit`.
5. Append `"tests/rules/test_risk_scan.py",` and `"tests/rules/test_phase_coverage.py",` to `PLANNING_TEST_MODULES` in `tests/test_no_live_provider.py`; no other line changes.

## Files you may touch

`src/bureau/rules/risk_surfaces.py`, `src/bureau/rules/coverage.py`, `tests/rules/test_risk_scan.py`, `tests/rules/test_phase_coverage.py`, `tests/test_no_live_provider.py` (module lines only).

Anything else: stop and report.

## Mutation checks (BR-6)

Apply each mutant alone to a clean tree, run the named test (must fail), revert, rerun (must pass). Record both runs in the handoff. Stage your finished work first; at the end `git diff --exit-code -- src` must exit 0, so no left-over mutant remains. No mutant is ever committed.

| Mutant | Change | Must go red |
|---|---|---|
| M10-a | `check_phase_coverage` stops reporting unscanned commits | `test_unscanned_commit_reported` |
| M10-b | a BLOCKED (or raised-blocker) verdict counts as passing | `test_blocked_verdict_does_not_cover` |
| M10-d | `scan_commit` ignores project tags | `test_tag_only_commit_is_flagged` |
| M10-e | the verdict range excludes its head commit | `test_range_includes_head_commit` |

## Checkpoint (green before the next prompt)

Seams under test: `parse_risk_tags`, `scan_commit`, `check_phase_coverage`, `next_review_window` (public pure functions)

Load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify these seam tests before handoff (break the guarded behaviour, see red, restore, rerun green).

```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
uv run pytest tests/rules/test_risk_scan.py tests/rules/test_phase_coverage.py tests/rules/test_rules_unit.py tests/test_layering.py tests/test_no_live_provider.py -v
```

Expected: 0 failed, 0 errors, 0 skipped (no database involved).

Then `git add` your files and run the guard checks, which compare the tree with `14bbf42` (new files are seen only once added). Every command must exit 0.

```bash
git diff --exit-code 14bbf42 -- tests/api/test_mcp_and_e2e_build_review_cold.py tests/providers/test_spawn_accounting.py tests/test_layering.py tests/schema/test_schema_catalog.py tests/repositories/test_job_leases.py tests/rules/test_rules_unit.py tests/worker/test_spawn_phase_build_review_cold.py tests/worker/test_planning_e2e.py tests/worker/test_sandbox_seams.py tests/ops/test_run_report.py tests/api/test_validation_errors.py tests/api/test_interviews_mcp.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/services/test_interviews_service.py tests/services/test_intake_routing_unit.py tests/worker/test_intake_guard_unit.py
test -z "$(git diff -U0 14bbf42 -- tests/test_no_live_provider.py | command grep -E '^[+-]' | command grep -vE '^(\+\+\+|---) ' | command grep -vE '^\+    "tests/[a-z0-9_/]+\.py",$')"
git diff --exit-code 14bbf42 -- tests/worker/test_cold_stager.py tests/worker/test_conductor_unit.py tests/worker/test_cold_artifact_review.py
git diff --exit-code 14bbf42 -- tests/worker/test_planning_producer_unit.py
git diff --exit-code 14bbf42 -- docs/spec.md
```

```bash
test -z "$(git diff 14bbf42 -- . ':(exclude)uv.lock' | command grep -nEi 'claude[.]ai|/[U]sers/|/home/[a-z]|@gmail\.|@[n]ovadiem|\b(10|192\.168|172\.(1[6-9]|2[0-9]|3[01]))\.[0-9]+\.[0-9]+')"
```

## Commit

Read the message against the cleanroom rule, then commit on the run branch. Subject: `Add per-commit risk scan and coverage rules`. Last line:

```text
Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
```

(or your own model's trailer line). Do not push. Hand off with the commands run, their pass/skip counts, the mutation results and anything you did not verify.
