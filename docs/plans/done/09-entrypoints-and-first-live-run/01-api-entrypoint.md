# 01 — bureau-manifold: API entrypoint `bureau.api.main`

Coder: The Systemsmith (model tier strong, `opus`)
Execution-profile: role-default
Plan: `../09-entrypoints-and-first-live-run.md` Phase 1 C1. Run spec: System components (`src/bureau/api/main.py`), D-1..D-4, R-1..R-3, AC-1, AC-2, AC-3, AC-5, AC-24 (API half). Analog to mirror: `ops/migrate.py:main` (argparse, `main(argv) -> int`, fixed `Refused:` lines, exit 2).
Reviewability: new `src/bureau/api/main.py` and new `tests/api/test_api_entrypoint.py`; no generated files, no lockfile change. Stop instead of editing `src/bureau/api/app.py` or `src/bureau/api/auth.py`; if either needs a change, report it.

## Do

1. Create `src/bureau/api/main.py` with these public names (contract, not implementation):
   - `BIND_REFUSED_MESSAGE = "Refused: --host must be a loopback IP literal (127.x.x.x or ::1)."`
   - `DB_URL_REFUSED_MESSAGE = "Refused: BUREAU_DATABASE_URL is not set."`
   - `AUTH_REFUSED_MESSAGE = "Refused: auth configuration is missing, invalid or open; Manifold never starts without a bearer check."`
   - `STORE_FAILED_MESSAGE = "Could not open the database ({name})."`
   - `ENV_DATABASE_URL = "BUREAU_DATABASE_URL"`
   - `is_loopback_literal(host: str) -> bool`: true iff `host == "::1"` exactly, or `ipaddress.IPv4Address(host)` parses and `.is_loopback`. Everything else is false: hostnames including `localhost`, `[::1]`, `::1%lo0`, `0:0:0:0:0:0:0:1`, `::ffff:127.0.0.1`, `127.1`, `127.000.000.001`, `""` (D-3, fail closed).
   - `load_auth(environ: Mapping[str, str]) -> AuthConfig`: calls the shipped `AuthConfig.from_env` (`src/bureau/api/auth.py`; env names `BUREAU_AUTH_MODE`, `BUREAU_AUTH_ISSUER`, `BUREAU_AUTH_AUDIENCE`, `BUREAU_JWT_SECRET`, `BUREAU_JWKS_URL`). Raises `InvalidRequestError` when `from_env` returns `None` (missing or `open`); an invalid-config error from `from_env` is also a refusal. The return type has no `None`, so `mypy --strict` rejects any path that hands `None` onward (D-2).
   - `build_app(store: Store, auth: AuthConfig) -> FastAPI`: exactly one call, `create_app(store, auth=auth, close_store_on_shutdown=True)`. Webhook secret, notifier, external context, probe client, host reader and JWKS client stay at their defaults (R-1, R-15).
   - `main(argv: list[str] | None = None, environ: Mapping[str, str] | None = None, *, serve: Callable[..., None] = uvicorn.run, store_factory: Callable[[str], Store] = PostgresStore) -> int`.
2. Order inside `main`, each step before the next: parse `--host` (default `127.0.0.1`) and `--port` (default 8000, restricted to 1..65535; out of range exits 2 through argparse); refuse a non-loopback host (stderr `BIND_REFUSED_MESSAGE`, return 2, before any environment read); read `BUREAU_DATABASE_URL` (unset or blank: `DB_URL_REFUSED_MESSAGE`, return 2); `load_auth` (any failure: `AUTH_REFUSED_MESSAGE`, return 2, no value echoed); `store_factory(dsn)` inside `try`/`except Exception as exc` printing `STORE_FAILED_MESSAGE.format(name=type(exc).__name__)` to stderr and returning 1 (no traceback, no exception text); `build_app`; `serve(app, host=host, port=port)`; return 0. `environ=None` means `os.environ`, resolved only after the host check; the `__main__` block passes it explicitly, `sys.exit(main(environ=os.environ))`. `main` is the only place reading the environment (R-3).
3. Tests in `tests/api/test_api_entrypoint.py`, pure unit, no port bound, no pool opened. Invented values only (`*.invalid`); reuse the HS256 and JWKS settings from `tests/api/_auth_tokens.py` where useful:
   - `test_refuses_without_a_usable_auth_config` (AC-1), parametrised over: no auth variable; `BUREAU_AUTH_MODE=open`; `open` plus any auth variable; an HS256 secret of 31 bytes; secret and JWKS URL both set; an `http://` JWKS URL; issuer missing. Each: return 2, stderr exactly `AUTH_REFUSED_MESSAGE`, injected store factory and serve never called, no environment value in stdout or stderr.
   - `test_refuses_a_non_loopback_bind` (AC-2) over `0.0.0.0`, `::`, `192.0.2.10`, `localhost`, `LOCALHOST`, `api.atlas-service.invalid`, `""`, `[::1]`, `::ffff:127.0.0.1`, `::1%lo0`, `0:0:0:0:0:0:0:1`, `127.1`, `127.000.000.001`: return 2, stderr exactly `BIND_REFUSED_MESSAGE`, the environment mapping passed is a spy recording zero reads, and the injected `store_factory` and `serve` are never called (AC-2: nothing else is read or built). `test_accepts_loopback_literals` over `127.0.0.1`, `127.0.0.2`, `::1` reaches serve.
   - `test_serves_an_authenticated_app_on_the_given_loopback_address` (AC-3): valid HS256 environment, serve called once with `host` and `port` as given and an app whose `user_middleware` contains `BearerAuthMiddleware`; `main` returns 0. `test_refuses_without_database_url`: return 2, exactly `DB_URL_REFUSED_MESSAGE`.
   - `test_app_factory_reads_no_environment` (AC-5): AST walk of `src/bureau/api/app.py` finds no `os.environ`, `os.getenv`, `environ` attribute or `getenv` call.
   - `test_module_entrypoint_refuses_with_an_empty_environment` (R-3 wiring): `subprocess.run([sys.executable, "-m", "bureau.api.main"], cwd=<repository root from Path(__file__)>, env={}, capture_output=True, text=True, timeout=30)` exits 2 with stderr exactly `DB_URL_REFUSED_MESSAGE` plus newline (default host passes, then the empty environment refuses). This proves the `__main__` block calls `main` with the real environment; no port is bound.
   - `test_store_factory_error_prints_class_name_only` (AC-24 API): injected factory raises `psycopg.ProgrammingError("bad conninfo password=leak-canary host=db.atlas-service.invalid")`; return 1, stderr exactly `Could not open the database (ProgrammingError).`, neither `leak-canary` nor `db.atlas-service.invalid` in either stream, serve never called.
4. Cleanroom (AC-20): IP literals in this prompt's files are only those in the index "Non-negotiable gotchas" allowlist.

## Checkpoint (green before 02)

Seams under test: `bureau.api.main.main` (refusal ordering, exit codes, fixed messages), `is_loopback_literal`, `load_auth`. Load `docs/conventions/tdd-seams.md` and mutation-verify these seam tests before handoff (for example: let `load_auth` return `None` on open mode, accept `localhost`, or print the exception text, and confirm a test goes red).

```bash
uv run ruff check .
uv run mypy src ops tests
uv run pytest -v tests/api/test_api_entrypoint.py
uv run pytest -v
git diff --quiet main -- tests/api/test_mcp_and_e2e_build_review_cold.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/services/test_intake_routing_unit.py tests/api/test_auth_off_by_default.py tests/api/test_auth_gate.py tests/api/test_auth_config.py tests/test_layering.py tests/schema/test_schema_catalog.py && echo guards-unchanged
```

The guard node ids in `00-index.md` "Guard tests" pass and their files stay unedited (AC-18, AC-19). `git diff main --stat` lists only the two new files (AC-20).
