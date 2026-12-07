# The Bureau: Manifold (2.0) — System Specification

- **Release:** **Manifold** (2.0; succeeds the 1.x *Folio* flat-file series at [Novadiem-Studio/bureau](https://github.com/Novadiem-Studio/bureau))
- **Visibility & License:** Public repository, published for inspection with no open-source license (all rights reserved)

---

## 1. Outcome & Bottleneck

- **Bottleneck in Bureau 1.x (*Folio*):** Run state, schemas, gates, and audit trails were distributed across 134 Markdown files (~24.2k lines), ~15 per-run text/JSON formats, and 62 Bash/Python scripts (~20.9k lines) on a local workstation. Coordinator models spent 17-35% of run tokens executing shell ceremonies, sessions risked stalls or orphaned wait loops on disconnect, in-place file edits overwrote Round-1 artifacts needed for evaluation replay, and interrupted runs frequently lacked complete token accounting.
- **Observable Outcome for *Manifold* (2.0):** Move execution onto a Linux worker host backed by **Postgres 17** and a deterministic **Python 3.12** step engine:
  1. **100% of runs** record spawn-by-spawn token accounting and immutable per-round artifact snapshots in Postgres, including aborted or quota-paused runs.
  2. **Parked runs consume 0 processes and 0 tokens**; the worker exits at every human gate and resumes when a command arrives from the Web Console, bare-root MCP server, or chat webhook.
  3. **Conductor token share drops below 5%** of run tokens by moving workflow routing, packet staging, risk-surface scanning, and gate execution into deterministic code.

---

## 2. Engineering & Cleanroom Rules

1. **Public-repository cleanroom:** No internal deployment hostnames, IP addresses, third-party product names, credentials, or private evaluation datasets appear in source, migrations, tests, or documentation. External service checks on the Ops surface read from a generic `health_probes` table configured per deployment; tests use invented fixtures only.
2. **Strict layering (`tests/test_layering.py`):**
   - `src/bureau/rules/` — pure functions (workflow transitions, risk surfaces, model routing, artifact AST lint, SHA pairing). Zero database, subprocess, or HTTP imports.
   - `src/bureau/repositories/` — the **only** layer in the request/worker path that imports `psycopg` or executes SQL.
   - `src/bureau/providers/` — `RuntimeProvider` protocol isolating `claude-cli`, `codex-cli`, and `openrouter` behind one config-swappable seam.
   - `src/bureau/services/` — coordinates repositories, pure rules, and providers. REST routes, MCP tools, and worker commands call the same service functions.
   - `src/bureau/api/` — FastAPI routes + low-level `mcp` 2.x stateless Streamable HTTP server (`POST` only, `guide_get` listed first, server `instructions` <= 2,000 chars).
   - `src/bureau/worker/` — `FOR UPDATE SKIP LOCKED` lease loop, Git mirror/worktree manager, `$TMPDIR` `O_NOFOLLOW` clean-room stager, and `os.setsid`/`os.killpg` subprocess runner.
3. **Database discipline:**
   - Plain numbered forward-only SQL files in `migrations/NNNN_*.sql`, applied by `ops/migrate.py` with SHA-256 checksums and session advisory locks under a non-superuser owner role.
   - **No business logic in SQL:** no functions, triggers, procedures, views, or `DO` blocks. Keys, foreign keys, unique constraints, and `CHECK` constraints only.
   - **Normalized tables & right-sized IDs:** Internal primary keys use `bigint GENERATED ALWAYS AS IDENTITY`. Zero `json`/`jsonb` columns for anything searched or filtered; structured child collections get normalized tables (`project_gates`, `checkpoint_options`, `routing_tiers`, etc.). `raw_payload` JSONB is permitted solely for unqueried ingest provenance.

---

## 3. Simplest-Model Baseline & Scope

- **In Scope (2.0 *Manifold*):**
  - Six engineering workflows: `build-review-cold`, `bug-fix`, `code-review`, `bureau-lite`, `execute-plan`, and `feature`, plus multi-run `campaigns`.
  - Monorepo layout: Python 3.12 backend managed by `uv` (`anyio==4.16.0`, `psycopg[binary]==3.3.6`, `psycopg_pool==3.3.3`, `fastapi==0.165.0`, `uvicorn==0.54.0`, `pydantic==2.14.1`, `pyjwt==2.15.1`, `mcp==2.3.0`, `cryptography==50.0.2`, `pytest==9.1.1`, `ruff==0.17.6`, `mypy==2.4.1`, `httpx2==2.16.2`) + Next.js `16.4.6` `web/` console (`React 19.3.0`, `Tailwind CSS 4.3.3`, `pnpm 9.15.9`).
  - Deterministic context assembly (tag-matched conventions/skills + Tree-Sitter symbol maps).
- **Out of Scope (2.0):**
  - Vector/embedding RAG pipelines (optional read-only memory adapter deferred to 2.1; **permanently forbidden** inside Cold Reviews).
  - Editorial and illustration workflows (deferred to 2.1).
  - Preference-modeling "Principal" agent.

---

## 4. Functional Requirements

- **FR-1 (Project Registry & Standing Policies):** `projects` stores `slug`, `github_repo`, `default_base_branch`, `allow_third_party_review` (`false` by default), `ci_covers_full_suite`, and AES-256-GCM `encrypted_test_env`, with child tables `project_gates` and `project_stack_tags`.
- **FR-2 (Command Inbox & Burst-and-Park Queue):** Every external input appends a row to `commands` and enqueues a `worker_jobs` row if the run has no active lease. Workers claim jobs via `FOR UPDATE SKIP LOCKED` with a heartbeat lease and exit cleanly whenever a run enters `awaiting_human`, `paused`, `complete`, or `failed`.
- **FR-3 (Narrowed Conductor Modes):** The worker invokes The Conductor model with strict JSON schema validation in three stateless modes only: `triage` (classify workflow + scope), `adjudicate` (route Challenger findings to `fix`, `overrule`, or `fork` on signals `1..9`), and `converse` (translate human chat commands into state updates or answers).
- **FR-4 (Immutable Versioned Artifacts):** Every produced `spec`, `plan`, `prompt`, `design_brief`, `design_manifest`, `diff`, or `repro` inserts a new `artifact_versions` row (`version_no`, `sha256`, `content_text`, `git_base_sha`, `git_head_sha`). Earlier versions are never mutated.
- **FR-5 (Clean-Room Cold Review & Auto-Memory Block):** `stager.py` materializes only the mode's declared inputs + `artifacts.sha256` into `/tmp/bureau-pkt-<random>` outside all Git trees using `O_NOFOLLOW` regular-file verification, strips `ANTHROPIC_API_KEY` in subscription CLI mode, sets `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`, denies write/shell tools, and validates the returned JSON verdict + two-way SHA-256 manifest coverage.
- **FR-6 (Fixer Escalation & Locked Reviewer Floor):** `rules/routing.py` advances rejected producers up `escalation_rungs` (`standard -> strong -> escalated`), recording `override_reason` on `spawns`. Reviewers are locked at `strong` minimum; quota exhaustion pauses the run at a checkpoint rather than downgrading review tier.
- **FR-7 (Committed-Repo Integration Gate & SHA Pairing):** `integration.py` resolves test/lint/typecheck gates from `base_sha` + `project_gates`, never from coder claims. Unlocking merge requires `gate_runs.head_sha == verdicts.git_head_sha == branch HEAD` with both green.
- **FR-8 (GitHub Delivery Hygiene):** Code-changing workflows link/create an issue, create an isolated worktree + `[skip ci]` draft PR, push intermediate backups to `refs/backup/<branch>`, push to the PR head only at integration/ready gates, and merge exclusively with `merge_method="merge"` after `[EXTERNAL-ACTION]` approval.
- **FR-9 (Guaranteed Spawn Accounting):** The subprocess wrapper writes `spawns` (`status='started'`) before launch and records `ended_at`, `status`, `turns`, and token counts (`input`, `cache_create`, `cache_read`, `output`, `advisor`) inside a `finally` block on every exit path, rotating CLI credentials per spawn when configured via a `0600` token file.
- **FR-10 (Three-Surface Control Plane):**
  - **Web Console (`web/`):** 4-zone console (`Telemetry + Dispatch Bar`, `Priority Gate Inbox + 3-Column Board`, `Docked Run Workspace + Chat + Version Diff`, and `Host/Probe Ops + Workflows & Routing`).
  - **Bare-Root MCP (`src/bureau/api/mcp_server/`):** Served at `/` on its dedicated `mcp.` host (`POST` Streamable HTTP, `/mcp` accepted as an alias) with `guide_get` first, plus object-first tools: `project_list`, `project_upsert`, `run_create`, `run_list`, `run_get`, `run_message`, `run_update`, `checkpoint_list`, `checkpoint_decide`, `artifact_get`, `artifact_diff`, `campaign_create`, `campaign_get`.
  - **Webhook / Chat Notification Adapter:** Outbound checkpoint cards + idempotent inbound decision/reply webhook.

---

## 5. Normalized Postgres 17 Schema (`migrations/0001_initial.sql`)

All internal primary keys are `bigint GENERATED ALWAYS AS IDENTITY`. All timestamps are `timestamptz`.

1. **`projects`**: `id`, `slug (unique)`, `github_repo`, `default_base_branch`, `allow_third_party_review (bool)`, `ci_covers_full_suite (bool)`, `encrypted_test_env (bytea)`, `created_at` + child tables **`project_gates`** `(id, project_id, name, command, local_only)` and **`project_stack_tags`** `(project_id, tag)`.
2. **`routing_tiers`** `(runtime, tier, model_slug, primary key (runtime, tier))`, **`role_policies`** `(role_key pk, default_tier, fresh_context_required, floor_tier)`, **`escalation_rungs`** `(runtime, bounce_no, target_tier, primary key (runtime, bounce_no))`.
3. **`campaigns`** `(id, slug unique, title, status, quota_pause_pct, created_at)` + **`campaign_runs`** `(id, campaign_id, seq_no, run_id nullable, brief_text)` + **`campaign_dependencies`** `(campaign_run_id, depends_on_seq_no)`.
4. **`runs`**: `id`, `slug (unique)`, `project_id`, `campaign_id`, `workflow`, `status`, `phase`, `runtime`, `full_tilt (bool)`, `worktree_path`, `branch`, `base_sha`, `head_sha`, `issue_number`, `pr_number`, `created_at`, `updated_at`, `closed_at` + **`run_scope_paths`** `(run_id, path_glob)` + **`run_decisions`** `(id, run_id, decision_key, decision_value, created_at)`.
5. **`commands`**: `id`, `run_id`, `source ('web'|'mcp'|'webhook'|'system')`, `kind ('dispatch'|'message'|'checkpoint_decide'|'set_full_tilt'|'shift_workflow'|'pause'|'resume'|'cancel')`, `actor`, `body_text`, `raw_payload (jsonb nullable)`, `processed_at`, `created_at`.
6. **`worker_jobs`**: `id`, `run_id`, `status ('pending'|'leased'|'done'|'failed')`, `leased_by`, `lease_expires_at`, `attempts`, `last_error`, `created_at` (partial unique index on `(run_id)` where `status IN ('pending', 'leased')`).
7. **`spawns`**: `id`, `run_id`, `role`, `host`, `configured_model`, `actual_model`, `override_reason`, `attempt_no`, `is_rework (bool)`, `status ('started'|'complete'|'failed'|'timed_out'|'terminated')`, `turns`, `input_tokens`, `cache_create_tokens`, `cache_read_tokens`, `output_tokens`, `advisor_tokens`, `started_at`, `ended_at`.
8. **`artifact_versions`**: `id`, `run_id`, `kind`, `name`, `version_no`, `sha256 (char(64))`, `content_text`, `git_base_sha`, `git_head_sha`, `created_by_spawn_id`, `created_at`, `UNIQUE(run_id, kind, name, version_no)`.
9. **`checkpoints`**: `id`, `run_id`, `seq_no`, `kind`, `status ('open'|'resolved'|'superseded')`, `artifact_version_id`, `question`, `decision_text`, `decided_source`, `raised_at`, `resolved_at` + **`checkpoint_options`** `(id, checkpoint_id, ordinal, option_key, label)` + **`checkpoint_signals`** `(checkpoint_id, signal_code)`.
10. **`gate_runs`**: `id`, `run_id`, `checkpoint_id`, `mode ('local'|'ci')`, `head_sha (char(40))`, `gate_name`, `exit_code`, `duration_ms`, `log_text`, `outcome_tag`, `created_at` + **`gate_run_surfaces`** `(gate_run_id, surface_code)`.
11. **`verdicts`** `(id, run_id, checkpoint_id, spawn_id, review_mode, artifact_version_id, git_head_sha, diff_sha, decision, created_at)` + **`findings`** `(id, verdict_id, code, severity, root_domain, anchor_path, anchor_quote, summary, status, closed_by_spawn_id, overrule_reason, created_at)`.
12. **`lessons`**: `id`, `run_id`, `failure_signature`, `status ('promoted'|'deferred'|'scoped_local')`, `artifact_patched`, `defer_reason`, `created_at` + **`health_probes`** `(id, slug unique, display_name, target_url, expected_status, enabled)`.

---

## 6. Phased Milestones & 1:1 Acceptance Criteria

### Milestone 1: Core Spine + `build-review-cold` + Bare-Root MCP
- **AC-1 (Normalized Schema, Migrations & Lease Queue):** `ops/migrate.py` applies `0001_initial.sql` cleanly as a non-superuser role with zero SQL functions/triggers/searchable JSONB; `tests/test_layering.py` enforces repository isolation; concurrent `pytest` proves `SKIP LOCKED` never double-leases a run (*red if two workers claim the same `run_id`*).
- **AC-2 (Clean-Room Cold Reviewer):** `stager.py` stages a diff packet in `/tmp` outside any Git tree with `O_NOFOLLOW` checks and `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`, validates verdict JSON + `diff_sha`, and rejects a mutated diff or symlink (*red if a 1-byte post-stage edit or symlink passes*).
- **AC-3 (`build-review-cold` + Bare-Root MCP End-to-End):** `guide_get`, `project_upsert`, `run_create`, `run_list`, `run_get`, `run_message`, and `checkpoint_decide` work over stateless `POST /` Streamable HTTP; `build-review-cold` drives issue -> worktree -> `[skip ci]` draft PR -> coder -> local check -> cold Challenger -> `external_action` gate -> merge commit (*red if `/mcp` is required on the dedicated host, if squash-merged, or if merged without gate approval*).
- **AC-4 (Guaranteed Spawn Accounting):** Every normal, failed, or `SIGTERM`-interrupted spawn closes its `spawns` row with exact token counts or explicit terminal status (*red if any run ends with an open `started` spawn*).

### Milestone 2: Modular Web Console + Chat Webhook + Ops Probes
- **AC-5:** 4-Zone Next.js 16.4.6 Console (`web/`) with typed API bindings, gate controls, and live run chat.
- **AC-6:** Idempotent inbound/outbound webhook bridge (inline buttons + text replies).
- **AC-7:** Generic `health_probes` + host cgroup/runner/quota telemetry tab behind OAuth SSO.

### Milestone 3: Full Workflows (`feature`, `execute-plan`, `bureau-lite`, `bug-fix`, `code-review`)
- **AC-8:** Immutable `spec`/`plan` versioning (`v1 -> v2` diff) + `design_model` and `grill` gates.
- **AC-9:** `markdown-it-py` AST preflight checking `AC` coverage and `EXTERNAL-ACTION` gates.
- **AC-10:** `risk_surfaces.py` S1-S5 commit scanner + `bureau-lite` coverage enforcement.
- **AC-11:** Hard `allow_third_party_review` gate in code + `< 10%` Conductor token share.

### Milestone 4: Campaigns + Reference Replay + Production Deployment
- **AC-12:** `campaign_scheduler.py` with 80%-quota band pause.
- **AC-13:** `eval/replay.py` harness over external held-out cases.
- **AC-14:** Production cutover on the remote Linux host with nightly encrypted offsite backups.
