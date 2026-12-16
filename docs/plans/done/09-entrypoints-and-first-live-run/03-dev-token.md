# 03 — bureau-manifold: `ops.dev_token`

Coder: The Systemsmith (model tier strong, `opus`)
Execution-profile: role-default
Plan: `../09-entrypoints-and-first-live-run.md` Phase 1 C1 (dev token). Run spec: R-5, D-5, AC-6; messages in System components. Analog to mirror: `ops/migrate.py` (module layout, `main(argv, ...) -> int`); `TokenVerifier` and `AuthConfig` in `src/bureau/api/auth.py`.
Reviewability: new `ops/dev_token.py`, new `tests/ops/__init__.py`, new `tests/ops/test_dev_token.py`; no generated files. Stop instead of changing `load_auth` from prompt 01 beyond importing it.

## Do

1. Create `ops/dev_token.py`:
   - `TOKEN_TTL_SECONDS = 900`, `DEV_SUBJECT = "dev-operator"`.
   - `JWKS_REFUSED_MESSAGE = "Refused: dev_token mints HS256 bearers only; the configured auth uses JWKS."`
   - `main(argv: list[str] | None = None, environ: Mapping[str, str] | None = None, *, now: Callable[[], float] = time.time) -> int`. It reuses `load_auth` and `AUTH_REFUSED_MESSAGE` from `bureau.api.main`. Missing, invalid or open config: stderr `AUTH_REFUSED_MESSAGE`, return 2. Config with a JWKS URL: stderr `JWKS_REFUSED_MESSAGE`, return 2. Otherwise print exactly one line, `jwt.encode({"iss", "aud", "sub", "iat", "exp"}, secret, "HS256")` (`pyjwt` is already a dependency), with `exp - iat == 900`, and return 0. Print nothing else, so `TOKEN=$(.venv/bin/python -m ops.dev_token)` works. `environ=None` means `os.environ`; the `__main__` block passes it explicitly, `sys.exit(main(environ=os.environ))`.
   - Never print the secret, issuer, audience or JWKS URL on any path.
2. Create `tests/ops/__init__.py` (empty, matching the other test packages) and `tests/ops/test_dev_token.py`:
   - `test_mints_a_token_the_entrypoint_app_accepts` (AC-6): with an HS256 environment, `main(environ=...)` returns 0 and prints exactly one line; `TokenVerifier(load_auth(env)).verify(token)` passes; `exp - iat == 900`; and `GET /v1/projects` on the app built by `load_auth(env)` + `build_app(stub_store, auth)` (same pattern as prompt 02: a plain `TestClient(app)`, not the `with` form, so no lifespan runs and `build_app`'s `close_store_on_shutdown=True` never closes the stub) with that bearer returns 200.
   - `test_refuses_jwks_open_missing_or_invalid`: each case returns 2 with the fixed message and never prints the secret, issuer, audience or JWKS URL.
   - `test_module_entrypoint_refuses_with_an_empty_environment` (wiring): `subprocess.run([sys.executable, "-m", "ops.dev_token"], cwd=<repository root from Path(__file__)>, env={}, capture_output=True, text=True, timeout=30)` exits 2, stdout empty, stderr exactly `AUTH_REFUSED_MESSAGE` plus newline. The repository root as `cwd` is what makes `ops` importable, the same way the operator runs it.
3. Fixtures use invented values (`*.invalid`); no IP literals needed (AC-20).

## Checkpoint (green before 04)

Seams under test: `ops.dev_token.main` (token claims, refusal matrix, output discipline) and its acceptance by the entrypoint-built app. Load `docs/conventions/tdd-seams.md` and mutation-verify before handoff (for example: change `exp` to 600 s, or print the secret in a refusal, and confirm a test goes red).

```bash
uv run ruff check .
uv run mypy src ops tests
uv run pytest -v tests/api/test_api_entrypoint.py tests/ops/test_dev_token.py
uv run pytest -v
git diff --quiet main -- tests/api/test_mcp_and_e2e_build_review_cold.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/services/test_intake_routing_unit.py tests/api/test_auth_off_by_default.py tests/api/test_auth_gate.py tests/api/test_auth_config.py tests/test_layering.py tests/schema/test_schema_catalog.py && echo guards-unchanged
```

Guard node ids in `00-index.md` "Guard tests" pass, files unedited (AC-18, AC-19); diff adds only the three new files (AC-20).
