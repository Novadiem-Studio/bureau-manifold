# 01 — bureau-manifold: `markdown-it-py` pin and pure AST preflight

Coder: The Systemsmith (model tier strong)
Execution-profile: role-default
Plan: `../05-planning-workflows-and-ast-preflight.md` §2 (AST preflight chunk) and §3 (project `AC-9`). Analog to mirror: `src/bureau/rules/interview.py` (pure Markdown rules, domain errors).
Acceptance: AC-1, AC-2, AC-3 (run-local).
Reviewability: `pyproject.toml`, `uv.lock` (generated), one line each in `docs/spec.md` § 3 and `project-context.md`, new `src/bureau/rules/ast_preflight.py` and its test. Stop if anything would need wiring into the worker; nothing calls this module until prompt 06.

Load `novadiem-engineering`, `AGENTS.md`, `project-context.md`. No live provider, no paid API, no push. Public repo: invented fixture text only.

## Do

1. Pin `markdown-it-py==4.4.0` in `pyproject.toml` `[project].dependencies` with `uv add "markdown-it-py==4.4.0"` (or edit the list and run `uv lock`). Never hand-edit `uv.lock`. Confirm the lock gains `markdown-it-py` 4.4.0 and `mdurl`. This reads the public package index at build time only and changes no external state; it is the one network read in this job. If 4.4.0 does not resolve, stop and report.
2. Add the pin to the version list in `docs/spec.md` § 3 and in `project-context.md` "Technical Constraints".
3. New `src/bureau/rules/ast_preflight.py`, pure (no I/O):
   - `PreflightError(code, artifact, unit, detail)` and `PreflightReport` (a tuple of errors in sorted order).
   - `check_spec_plan(spec_md, plan_md) -> PreflightReport`, `check_prompts(spec_md, plan_md, prompts_md) -> PreflightReport`, `format_report(report) -> str` (rework notes naming artifact, unit and offending term or `AC-N`), `contract_text() -> str` (every rule below rendered for a producer, built from the constants, no second copy of any list).
   - Exported constants: `REQUIRED_SPEC_HEADINGS`, `EXTERNAL_ACTION_MARKER`, `EXTERNAL_ACTION_WORDS`, `EXTERNAL_ACTION_PHRASES`, `NEGATIONS`.
   - Parse with `MarkdownIt("commonmark").enable("table")` and walk `heading_open`, `inline`, `fence` and `code_block` tokens.
4. Rules the module implements:
   - **Error codes:** `missing_heading`, `ac_none_defined`, `ac_unplanned`, `ac_unprompted`, `ac_undefined`, `external_action_ungated`.
   - **Required H2s:** `spec.md` needs `Requirements`, `Acceptance criteria`, `Architecture`, `Design-model summary`; `plan.md` and `prompts.md` each need at least one H2. Match: the H2 inline text, trimmed and lowercased, equals the required name or starts with it followed by a space, `:` or `(`. "Acceptance criteria (run-local)" matches; "Acceptance" does not.
   - **Units:** H2 and H3 sections of `plan.md`; H2 sections of `prompts.md`.
   - **AC definitions:** only inside the spec's "Acceptance criteria" section (up to the next H2). A definition is an `AC-\d+` token that is the first content of a list item's paragraph, or of an H3 to H6 heading, after an optional opening `**` or `__` and optional backticks. Any other `AC-\d+` in that section is neither a definition nor a reference. A repeated definition counts once. A section with none is `ac_none_defined`.
   - **AC references:** every `AC-\d+` in a plan or prompt unit's inline and code text (fences included), except a token directly preceded by the word `project` (case-insensitive, an optional backtick between), which is ignored.
   - `ac_unplanned`: defined, referenced by no plan unit. `ac_unprompted`: defined, referenced by no prompt unit. `ac_undefined`: referenced, not defined.
   - **External actions:** a unit is external if its text (inline and code), lowercased with whitespace runs collapsed, matches a word-boundary pattern for one entry. It must then contain `[EXTERNAL-ACTION]` (a marker inside a fence counts).
     - `EXTERNAL_ACTION_WORDS`: `deploy`, `deploys`, `deployed`, `deployment`, `publish`, `publishes`, `published`, `merge`, `merges`, `merged`, `push`, `pushes`, `pushed`, `production`.
     - `EXTERNAL_ACTION_PHRASES`: `send an email`, `send the email`, `send email`, `email the`, `post to slack`, `send a slack message`, `post to the channel`, `send a message to`, `fire the webhook`, `call the webhook`, `post to the webhook`, `dns record`, `update dns`, `change dns`, `charge the card`, `issue a refund`, `make a payment`, `send payment`, `open a pr`, `open the pr`, `open a pull request`, `create a pull request`, `create a pr`, `open an issue`, `create an issue`, `file an issue`, `comment on the pr`, `comment on the issue`.
     - `NEGATIONS`: `not`, `never`, `no`, `without`, `don't`, `do not`, `must not`. A match is ignored when a negation appears within the three words before it in the same sentence.
     - The words "release", "send", "delete" and "webhook" alone stay out on purpose. Add a `shortcut:` comment stating that external steps phrased outside the lexicon pass here and are left to the cold review.
5. New `tests/rules/test_ast_preflight.py`:
   - one failing fixture per error code, and a conforming fixture with zero errors;
   - marker present is clean; no term and no marker is clean; a reference inside a fence counts; two calls on the same input return equal reports;
   - a criterion body citing "project `AC-12`" and "see AC-4" adds no definition; a plan citing "project `AC-20`" raises no `ac_undefined`; the heading match cases above;
   - parametrized over every entry of `EXTERNAL_ACTION_WORDS` and `EXTERNAL_ACTION_PHRASES`: unmarked is an error, marked is clean; "never push" and "do not open a PR" are clean; "push the tag" is an error;
   - `contract_text()` names every constant's entries, and states each rule that has no constant in its own sentence carrying a probe phrase that appears nowhere else in the contract (prompt 05 asserts the same probes on every producer prompt, so deleting any one rule's sentence must turn a test red): heading match rule, `Acceptance criteria (run-local)`; AC definition form, `first content of a list item`; reference exception, `preceded by the word project`; unit rule, `each H2 or H3 section of plan.md is one unit`. Test each probe occurs exactly once in `contract_text()`.

Consumed later: prompts 05, 06 and 07 import these functions and constants.

## Checkpoint (green before 02)

Seams under test: `check_spec_plan`, `check_prompts` (the error report for a given Markdown input) and `contract_text`. Load `docs/conventions/tdd-seams.md` and mutation-verify (for example: drop the negation window, or count a body cross-reference as a definition, and see the tests go red).

```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
uv run pytest -v -rs tests/rules/test_ast_preflight.py tests/test_layering.py
```

These two files use no database: 0 failed and 0 skipped, with or without `BUREAU_TEST_ADMIN_DATABASE_URL`. AC-1 also needs `uv run mypy` to pass with `markdown_it` imported under strict mode.

**Integration gate P1** (this is the last prompt of the phase). `ADMIN_DSN` is the local admin DSN from `AGENTS.md` § 5.

```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
env -u BUREAU_TEST_ADMIN_DATABASE_URL -u CI uv run pytest -v -rs
BUREAU_TEST_ADMIN_DATABASE_URL="${ADMIN_DSN:?set ADMIN_DSN, see AGENTS.md § 5}" uv run pytest -v -rs
git diff --exit-code 390a945 -- tests/api/test_interviews_mcp.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/api/test_mcp_and_e2e_build_review_cold.py tests/services/test_interviews_service.py tests/services/test_intake_routing_unit.py tests/worker/test_intake_guard_unit.py tests/providers/test_spawn_accounting.py tests/test_layering.py tests/schema/test_schema_catalog.py tests/repositories/test_job_leases.py tests/worker/test_cold_stager.py
```

Without the variable: 0 failed, every skip reason is `Postgres 17 test server unavailable`. With it: 0 failed, 0 skipped, 1 deselected. The `git diff` exits 0, and the FR-11 tests listed in `00-index.md` "Guard tests" are green.

## Commit

Commit this prompt's work on the worktree branch. Do not push and do not open a pull request.
