# 09 — bureau-manifold: `live` pytest marker and the one live test

Coder: The Systemsmith (model tier strong, `opus`)
Execution-profile: role-default
Plan: `../09-entrypoints-and-first-live-run.md` Phase 2 C3 (marker, live test) and Integration gate P2. Run spec: R-9, D-14, AC-17, AC-18. Analog to mirror: the existing `markers` and `addopts` block in `pyproject.toml` (`postgres` marker, `--strict-markers`).
Reviewability: `pyproject.toml` (modified: one marker, one `addopts` fragment), new `tests/live/__init__.py`, new `tests/live/test_first_live_check_live.py`; no lockfile change, no CI workflow change. Stop instead of editing `.github/workflows/ci.yml`: `addopts` makes CI's plain `uv run pytest -v` skip the live test on its own.

## Do

1. In `pyproject.toml` under `[tool.pytest.ini_options]`: add to `markers` a `live` entry (for example `"live: runs against a real claude job; selected only with -m live, never in CI"`) and extend `addopts` to `"--tb=short --strict-markers -m \"not live\""`. A later `-m live` on the command line overrides it (D-14).
2. Create `tests/live/__init__.py` (empty) and `tests/live/test_first_live_check_live.py` with exactly one test, `test_first_live_check_passes_for_the_named_run`, marked `@pytest.mark.live`. It reads `BUREAU_LIVE_RUN_SLUG` and `BUREAU_DATABASE_URL` and FAILS (not skips) when either is missing, since someone selected it on purpose. It then calls `ops.first_live_check.main(["--run-slug", slug], environ=os.environ)` and asserts the return code is 0 (the seven PASS lines print to the terminal for the operator). Contains no repository name, path or DSN.

## Checkpoint (green before Integration gate P2)

Seams under test: none — this prompt is test-collection configuration plus a thin wrapper test with no logic of its own; its behaviour is the AC-17 collection check below.

```bash
uv run ruff check .
uv run mypy src ops tests
uv run pytest --collect-only -q | grep -c tests/live/ ; uv run pytest --collect-only -q -m live
uv run pytest -v
git diff --quiet main -- tests/api/test_mcp_and_e2e_build_review_cold.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/services/test_intake_routing_unit.py tests/api/test_auth_off_by_default.py tests/api/test_auth_gate.py tests/api/test_auth_config.py tests/test_layering.py tests/schema/test_schema_catalog.py && echo guards-unchanged
```

The first collect line prints `0`; the second lists exactly `tests/live/test_first_live_check_live.py::test_first_live_check_passes_for_the_named_run` (AC-17). Guard node ids in `00-index.md` "Guard tests" pass (AC-18, AC-19).

Integration checkpoint P2 (Conductor): the P1 commands over the whole diff, CI green on the PR head with zero postgres skips (`CI=true` makes `pg_admin_dsn` fail instead of skip), and `git diff main --stat` listing only C1, C2 and C3 files (prompts 01 to 09). Reviewer greps the diff for IP literals against the allowlist in `00-index.md` (AC-20). The PR stays a draft and is not merged before prompt 10, so anything the live job surfaces is fixed on this branch.
