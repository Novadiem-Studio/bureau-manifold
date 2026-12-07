# 05 — repo root: ExecutionSandbox and CredentialProvider seams

Coder: The Systemsmith
Execution-profile: role-default
Plan: `../02-interview-and-external-bridge.md` Scope & Chunks C4. Run spec decisions D-19, D-20; requirements R-11, R-12; AC-11, AC-12. Analog to mirror: `DeliveryTransport` Protocol with `GhCliDeliveryTransport` / `LocalBareRepoDeliveryTransport` (`src/bureau/worker/github_delivery.py`) for a protocol with a default and a test implementation; the existing `oauth_token_file` handling in `src/bureau/providers/claude_cli.py`.
Reviewability: authored surface is new `src/bureau/worker/sandbox.py`, new `src/bureau/providers/credentials.py`, edits to `src/bureau/worker/runner.py` (`StepWorker.__init__`, `_run_local_gates` call sites, the `GuaranteedSpawnRunner` construction) and `src/bureau/providers/claude_cli.py`, and tests. No migration, no `stager.py` signature change, no interview code. Stop at default-behaviour parity: if an existing test needs editing beyond adding a recording wrapper, you have changed behaviour; stop and report.

## Context

Execution and credentials move behind swappable seams with identical default behaviour, so a future container sandbox or multi-tenant credential store shares one worker engine. Independent of prompts 01-04 in contract terms; ordered last because prompt 03 also edits `runner.py` (`step_once`, `_latest_task_brief`). Credentials are the silent-failure surface here: a provider must never reopen the `ANTHROPIC_API_KEY` strip (no direct Anthropic API; Claude runs on the host subscription token only) and the token is read per spawn so rotation works. No paid calls, no real hosts.

## Do

1. **`src/bureau/worker/sandbox.py` (new).** `ExecutionSandbox` Protocol with `run_gate(worktree_path, command, *, timeout_seconds) -> GateCommandResult` (`GateCommandResult` and `GitWorktreeManager.run_gate_command` are in `src/bureau/worker/git_ops.py`) and `invoke_runtime(provider, spec) -> ProviderResult` (`ProviderResult`, `SpawnSpec`, the `RuntimeProvider` Protocol and `GuaranteedSpawnRunner` are in `src/bureau/providers/base.py`). `LocalSubprocessSandbox(git_manager)` delegates `run_gate` to `GitWorktreeManager.run_gate_command` and `invoke_runtime` to `provider.invoke`. `SandboxedRuntimeProvider(sandbox, provider)` implements `RuntimeProvider` by routing `invoke` through `sandbox.invoke_runtime`. `providers/` must not import `worker/` (D-19).
2. **`src/bureau/worker/runner.py`.** `StepWorker.__init__` gains `sandbox: ExecutionSandbox | None = None`, defaulting to `LocalSubprocessSandbox(git_manager)`. Build `GuaranteedSpawnRunner(store, SandboxedRuntimeProvider(self._sandbox, provider))` so coder and cold-reviewer spawns both pass through the sandbox with no change to `stager.py`. `_run_local_gates` calls `self._sandbox.run_gate(...)` at both existing call sites. Nothing else in `runner.py` changes.
3. **`src/bureau/providers/credentials.py` (new).** `CredentialProvider` Protocol with `runtime_env(runtime: RuntimeId) -> dict[str, str]`; `HostFileCredentialProvider(claude_oauth_token_file: Path | None = None)` returning `{"CLAUDE_CODE_OAUTH_TOKEN": <token>}` for the claude runtime, `{}` when no file is configured; `read_secret_file_0600` moved here from `claude_cli.py` (`_read_secret_file_0600`) with identical error strings (`0600` regular file, `O_NOFOLLOW`; non-`0600` or symlink raises `InvalidRequestError`). GitHub App tokens are not modelled (D-20; `GhCliDeliveryTransport` keeps host `gh` auth).
4. **`src/bureau/providers/claude_cli.py`.** Import `read_secret_file_0600` from `credentials.py`. `build_claude_env(base_env, *, isolated, oauth_token_file=None, credentials=None)` merges `credentials.runtime_env("claude")` AFTER the allowlist filter; any returned key outside `{"CLAUDE_CODE_OAUTH_TOKEN"}` (including `ANTHROPIC_API_KEY`) raises `InvalidRequestError`; passing both `oauth_token_file` and `credentials` raises `InvalidRequestError`. `ClaudeCliProvider(..., oauth_token_file=None, credentials=None)` wraps `oauth_token_file` in a `HostFileCredentialProvider` when given, so existing callers keep working. Credentials are read inside each `invoke` (per spawn), never cached.

## Tests

- `tests/worker/test_sandbox_seams.py` (new): `LocalSubprocessSandbox.run_gate` runs `echo ok` in a tmp dir (exit 0) and strips a canary env var (mirror the canary check in `tests/api/test_mcp_and_e2e_build_review_cold.py`); `invoke_runtime` delegates to a fake provider; `SandboxedRuntimeProvider` through `GuaranteedSpawnRunner`, using the minimal store stub style from `tests/worker/test_cold_stager.py`, records the spawn.
- `tests/api/test_mcp_and_e2e_build_review_cold.py` (AC-11): pass a recording wrapper around `LocalSubprocessSandbox(git_manager)` into both `StepWorker(...)` constructions and assert it saw the gate commands and at least the coder and cold-reviewer spawns. Every existing assertion stays unchanged.
- `tests/providers/test_credentials.py` (new, AC-12): a `0600` regular file returns `CLAUDE_CODE_OAUTH_TOKEN`; a `0644` file and a symlink raise `InvalidRequestError`; no file returns `{}`; `build_claude_env` with a provider offering `ANTHROPIC_API_KEY` raises `InvalidRequestError`; both `oauth_token_file` and `credentials` raises; the file is re-read on each call (rotate the token between two calls and see the new value).
- `test_claude_cli_env_strips_api_key_disables_auto_memory_and_checks_token_mode` must pass UNMODIFIED.

## Checkpoint (green before close-out)

Seams under test: `StepWorker` with an injected `ExecutionSandbox` (every local gate and every coder and cold-reviewer spawn passes through it, end-to-end result unchanged); `build_claude_env` / `HostFileCredentialProvider` (token source, permission and symlink refusal, key allowlist, per-spawn read). Load the Bureau tdd-seams convention (path supplied by the Conductor at dispatch) and mutation-verify these seam tests before handoff (for example bypass the sandbox at one gate call site, let the allowlist accept `ANTHROPIC_API_KEY`, cache the token across calls, and confirm the matching tests fail; restore afterwards).

```bash
uv sync --locked
uv run ruff check .
uv run mypy src ops tests
BUREAU_TEST_ADMIN_DATABASE_URL=<local Postgres 17 admin URL> uv run pytest -v
```

All green, including the four existing tests named in the index and `uv sync --locked` clean. **Phase 2 integration gate here:** push the branch head to the PR and let CI run the full suite on Postgres 17 (CI is authoritative); then the run's close-out. Moving `docs/plans/todo/02-interview-and-external-bridge.md` to a done location is close-out bookkeeping, not part of this prompt.
