# 05 — bureau-manifold: producer plumbing (checkout, warm read-only argv, planning rules)

Coder: The Systemsmith (model tier strong)
Execution-profile: role-default
Plan: `../05-planning-workflows-and-ast-preflight.md` §2 (workflows chunk). Analogs to mirror: `GitWorktreeManager.create_worktree` in `src/bureau/worker/git_ops.py`, `build_claude_argv` in `src/bureau/providers/claude_cli.py`, `src/bureau/rules/interview.py`.
Acceptance: AC-16, AC-19; the `fork_options` part of AC-17 (run-local).
Reviewability: risk-tagged path (`src/bureau/providers/**`): exactly one new argv branch. Plus one method in `src/bureau/worker/git_ops.py`, new `src/bureau/rules/planning.py`, three new tests. No driver and no spawn here.

Load `novadiem-engineering`, `AGENTS.md`, `project-context.md`. No live provider (the argv tests call the pure builder and run nothing), no push.

Prerequisites (prompts 01, 03): `bureau.rules.ast_preflight` and `ProducerOutputError` exist.

## Do

1. `src/bureau/worker/git_ops.py`: `GitWorktreeManager.create_readonly_checkout(*, github_repo, base_branch, run_slug) -> tuple[Path, str]`: `ensure_mirror`, resolve `refs/remotes/origin/<base_branch>`, remove a stale path as `create_worktree` does, `git worktree add --detach <path> <base_sha>`. No branch, no commit, no push. The existing `remove_worktree` cleans it.
2. `src/bureau/providers/claude_cli.py`, `build_claude_argv`: add one branch for `read_only and not isolated`. Base argv is `claude_bin -p --output-format json --model <actual_model> --no-session-persistence`, plus `--json-schema <schema>` when set. The three results:
   - `isolated` (unchanged): base, `--setting-sources`, empty string, `--strict-mcp-config`, `--add-dir`, `str(cwd)`, `--tools`, `Read`.
   - coder, `read_only=False, isolated=False` (unchanged): base, `--permission-mode acceptEdits --allowedTools Read Edit Write Glob Grep Bash`.
   - new, `read_only=True, isolated=False`: base, `--setting-sources`, empty string, `--strict-mcp-config`, `--tools Read Glob Grep`. No `--add-dir`, `--permission-mode`, `--allowedTools`, `Edit`, `Write` or `Bash`.

   Comment the residual exposure: context the CLI loads outside these flags (such as a checkout `CLAUDE.md`) can still reach the producer, which has no write or shell tool.
3. New `src/bureau/rules/planning.py` (pure):
   - One block of phase names: `queued`, `triage`, `awaiting_triage_decision`, `awaiting_triage_fork`, `analysis`, `awaiting_analysis_fork`, `architecture`, `awaiting_design_model`, `spec_plan_review`, `awaiting_spec_plan_fork`, `prompts`, `prompts_review`, `awaiting_prompts_fork`, `planning_complete`.
   - `MAX_PLANNING_BOUNCES = 2`, `CONDUCTOR_ATTEMPTS = 3`.
   - Strict reply models, JSON schema strings and parsers raising `ProducerOutputError`: Analizer `{spec_md}`, Architect `{spec_md, plan_md}`, Spellwright `{prompts_md}`; each text 1 to 200,000 characters and not blank. Names: `ANALIZER_JSON_SCHEMA` / `parse_analizer_reply`, `ARCHITECT_JSON_SCHEMA` / `parse_architect_reply`, `SPELLWRIGHT_JSON_SCHEMA` / `parse_spellwright_reply`.
   - Prompt builders, all keyword-only: `build_analizer_prompt(title, brief, scope_globs, rework_notes, spec_md)`, `build_architect_prompt(workflow, title, brief, scope_globs, rework_notes, spec_md, plan_md)`, `build_spellwright_prompt(title, brief, scope_globs, rework_notes, spec_md, plan_md, prompts_md)`. Artifact arguments are the latest text or `None`. Each includes the brief (falling back to the title), the scope globs ("whole repository" when empty), rework notes, the latest artifacts, the JSON keys to return, and `ast_preflight.contract_text()` (never a copied rule list). The Analizer asks no questions: a thin brief means stating assumptions in `spec.md`. For `execute-plan`, tell the Architect that the brief is the plan document, either its text or a repo-relative path to read from the checkout.
   - `bounce_window_exhausted(spawn_starts, window_start) -> bool`: true when `1 + MAX_PLANNING_BOUNCES` or more starts are after `window_start`.
   - `ForkCause` enum: `F-C1` adjudicate routed a blocker to `fork`; `F-C2` window exhausted after a `fix` route; `F-C3` exhausted by producer schema failures; `F-C4` exhausted by preflight failures; `F-C5` Conductor schema failure in `triage`; `F-C6` the same in `adjudicate`.
   - `fork_options(cause, verdict_reviews_latest) -> tuple[CheckpointOption, ...]`, option keys in this order:

     | cause | options |
     |---|---|
     | F-C1, F-C6 | `revise`, `accept`, `cancel` |
     | F-C2, F-C3 | `revise`, `accept` only if `verdict_reviews_latest`, `cancel` |
     | F-C4, F-C5 | `revise`, `cancel` |
4. New `tests/rules/test_planning_rules.py`: schemas agree with models; size and blank limits; builders include scope and notes; the window helper. AC-19, for each of the three builders: the output contains `ast_preflight.contract_text()` verbatim; every `REQUIRED_SPEC_HEADINGS` entry, `EXTERNAL_ACTION_MARKER`, every `EXTERNAL_ACTION_WORDS` and `EXTERNAL_ACTION_PHRASES` entry and every `NEGATIONS` entry, iterated from the constants; and, asserted directly, the four rule probes prompt 01's `contract_text()` must contain once each: heading match rule `Acceptance criteria (run-local)`, AC definition form `first content of a list item`, reference exception `preceded by the word project`, unit rule `each H2 or H3 section of plan.md is one unit`. A fixture spec, plan and prompts written only from `contract_text()` pass `check_spec_plan` and `check_prompts` with zero errors; `fork_options` for every cause, with `accept` absent for F-C4 and for F-C2/F-C3 when the flag is false.
5. New `tests/worker/test_readonly_checkout.py`: a local bare repo through `repo_url_resolver`; HEAD is detached at the base; the mirror gains no branch; `remove_worktree` cleans up.
6. New `tests/providers/test_claude_argv_modes.py`: exact list equality for all three results.

Shared contract: prompts 06 and 07 call the checkout, parsers, builders, `bounce_window_exhausted` and `fork_options` exactly as named here.

## Checkpoint (green before 06)

Seams under test: `create_readonly_checkout`, `build_claude_argv`, the `src/bureau/rules/planning.py` parsers, builders and `fork_options`. Load `docs/conventions/tdd-seams.md` and mutation-verify (for example: add `Bash` to the warm read-only list, or drop `contract_text()` from one builder and see the AC-19 test go red).

```bash
uv run ruff check .
uv run mypy src ops tests
env -u BUREAU_TEST_ADMIN_DATABASE_URL -u CI uv run pytest -v -rs tests/rules/test_planning_rules.py tests/worker/test_readonly_checkout.py tests/providers tests/worker/test_cold_stager.py tests/test_layering.py
BUREAU_TEST_ADMIN_DATABASE_URL="${ADMIN_DSN:?set ADMIN_DSN, see AGENTS.md § 5}" uv run pytest -v -rs tests/rules/test_planning_rules.py tests/worker/test_readonly_checkout.py tests/providers tests/worker/test_cold_stager.py tests/test_layering.py
env -u BUREAU_TEST_ADMIN_DATABASE_URL -u CI uv run pytest -rs tests/api tests/services tests/repositories tests/schema tests/worker/test_intake_guard_and_brief.py tests/worker/test_intake_guard_unit.py
BUREAU_TEST_ADMIN_DATABASE_URL="${ADMIN_DSN:?set ADMIN_DSN, see AGENTS.md § 5}" uv run pytest -rs tests/api tests/services tests/repositories tests/schema tests/worker/test_intake_guard_and_brief.py tests/worker/test_intake_guard_unit.py
git diff --exit-code 390a945 -- tests/api/test_interviews_mcp.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/api/test_mcp_and_e2e_build_review_cold.py tests/services/test_interviews_service.py tests/services/test_intake_routing_unit.py tests/worker/test_intake_guard_unit.py tests/providers/test_spawn_accounting.py tests/test_layering.py tests/schema/test_schema_catalog.py tests/repositories/test_job_leases.py
test "$(git diff -U0 390a945 -- tests/worker/test_cold_stager.py | command grep -E '^[+-]' | command grep -vE '^(\+\+\+|---) ')" = "+        phase: str | None = None,"
```

`ADMIN_DSN` is the local admin DSN from `AGENTS.md` § 5. Without the variable: 0 failed, 0 errors, every skip reason is `Postgres 17 test server unavailable`. With it: 0 failed, 0 skipped. Both guard commands succeed; these runs cover the FR-11 guard tests, which stay green and unedited.

## Commit

Commit this prompt's work on the worktree branch. Do not push and do not open a pull request.
