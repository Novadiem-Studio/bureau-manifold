# Job 06 — build workflows and risk coverage · execution prompts

Canonical plan: `../06-build-workflows-and-risk-coverage.md` (read it first). The run's `spec.md` and `plan.md` refine it and are handed to each coder with its prompt; they are not in the repository. A bare `AC-n` here is run-local; a `docs/spec.md` criterion is written "campaign `AC-n`".

## How to run

- Execute 01 to 12 in order. Do not start a step until the previous checkpoint is green. All prompts are The Systemsmith, tier strong, run from the root of the run's worktree (base `14bbf42`), each ending in a commit on the run branch.
- No prompt pushes, opens, readies or merges a pull request. The Conductor owns delivery (issue, draft PR before prompt 01, pushes at each gate, ready after checkpoint 05); the Envoy merges with a merge commit.
- Single sub-app, this repo: `uv sync --locked`, `uv run ruff check .`, `uv run mypy src ops tests`, then `pytest` with `BUREAU_TEST_ADMIN_DATABASE_URL` pointed at a local Postgres 17. Without a server, Postgres tests skip; a skip is not a pass. **Precondition:** nothing listened on port 5432 when this folder was written. Before prompt 02, start a disposable server with `docker run -d --rm --name bureau3b-pg -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:5432:5432 postgres:17` (stop it with `docker stop bureau3b-pg` when the job ends). Prompts 04, 05, 10 and 12 cannot finish their mutation runs without one, and no phase gate can.
- Shipped analogs: `StepWorker` and `PlanningDriver` (phase machines), `run_cold_diff_review`, `tests/api/test_mcp_and_e2e_build_review_cold.py` (scripted-provider e2e), `migrations/0003_webhook_deliveries.sql`.

## Checkpoints

| Checkpoint | What | State |
|---|---|---|
| 01 | design-model (`spec.md` + `plan.md`) | done |
| 02 | build gate (this folder) | before prompt 01 |
| 03 | Integration gate P1 (CI on the PR head) | after prompt 05 |
| 04 | Integration gate P2 | after prompt 09 |
| 05 | Integration gate P3 | after prompt 12 |
| final | PR marked ready, handed to the Envoy | after 05 |

## Steps

### Phase P1: `bureau-lite` coverage (campaign `AC-10`)

- **01** — The Systemsmith · rules: per-commit scan and coverage (C1a-1). Depends on: nothing.
- **02** — The Systemsmith · repositories, migration 0006, git helpers (C1a-2). Depends on: 01.
- **03** — The Systemsmith · worker: `BuildHost` seam, no behaviour change (C1b-1). Depends on: 02.
- **04** — The Systemsmith · worker: `BureauLiteDriver` to the boundary (C1b-2). Depends on: 01, 02, 03.
- **05** — The Systemsmith · rules, worker, docs: merge unlock, `FR-7` sentence, e2e, gate P1 (C1c). Depends on: 04.

### Phase P2: `code-review` and `bug-fix`

- **06** — The Systemsmith · services, API, git: review targets and diff capture (C2a). Depends on: 05.
- **07** — The Systemsmith · worker: `CodeReviewDriver` (C2b). Depends on: 03, 04, 06.
- **08** — The Systemsmith · rules, worker: `bug-fix` repro stage (C2c). Depends on: 03.
- **09** — The Systemsmith · worker: `bug-fix` fix stage, merge, gate P2 (C2d). Depends on: 08 (and 07 for gate P2).

### Phase P3: provider gate, #35, token share (campaign `AC-11`)

- **10** — The Systemsmith · rules, providers: third-party gate (C3a). Depends on: 09.
- **11** — The Systemsmith · providers, repositories: reported model id, #35 (C3b). Depends on: 10.
- **12** — The Systemsmith · repositories, tests: token totals and share regression, gate P3 (C3c). Depends on: 11.

## Contracts between prompts

| Contract | Built | Consumed |
|---|---|---|
| `scan_commit`, `parse_risk_tags`, `rules/coverage.py` | 01 | 04, 05 |
| Commit scan store, `list_commits`, `capture_commit_diff`, `read_file_at`, `read_base_tip_file` | 02 | 04, 05 |
| `BuildHost` (incl. `latest_failure_feedback`) | 03 | 04, 05, 08, 09 (07's driver takes none; its test calls the `StepWorker` public delegate `handle_merge_decision`) |
| `runs.branch` / `runs.pr_number` as review target, `capture_target_diff` | 06 | 07 |
| `rules/bug_fix.py` | 08 | 09 |
| `SpawnStore.finish_spawn(actual_model=)` | 11 | 12 (run) |

## Non-negotiable gotchas

- No paid or metered calls: no OpenRouter call, key or balance read, no ElevenLabs, no live provider CLI.
- Public repo: cleanroom grep at every checkpoint. The bracketed letters in its pattern stop this folder matching itself; the regex is otherwise the plan's.
- The scope check excludes this folder, which the Conductor commits.
- Guard-file checks change form by position: nothing changed in the fakes or the producer test through 03; the producer-test block deletion from 04; the fake signature edits from 11 (the four existing fakes checked against `14bbf42`; the stubs this job created checked against prompt 10's commit, normally untouched).
- Temporary refusals: "bureau-lite merge unlock pending" (04 to 05), "bug-fix fix stage pending" (08 to 09). The Milestone 3 refusal shrinks at 04 and 07 and goes at 09.
- Every `finish_spawn` fake written in 03 to 10 takes `actual_model: str | None = None` from the start, so 11's new keyword breaks no stub. 11 fixes a stub that missed it (signature only) and stops on a fake anywhere else.
- `test_reported_model.py` is never listed in `tests/test_no_live_provider.py`.
- Migrations are forward-only; this job adds only `0006_commit_scans.sql`.
