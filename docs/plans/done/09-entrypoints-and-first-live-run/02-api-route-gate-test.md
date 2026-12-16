# 02 — bureau-manifold: every route refuses without a bearer

Coder: The Systemsmith (model tier strong, `opus`)
Execution-profile: role-default
Plan: `../09-entrypoints-and-first-live-run.md` Phase 1 C1 (AC-4 test). Run spec: R-4, AC-4, D-11, Drift F-4. Analogs to mirror: `_StubStore` and `_assert_fixed_401` in `tests/api/test_auth_gate.py` (read and copy the pattern; do not import from or edit that guard file), token values in `tests/api/_auth_tokens.py`.
Reviewability: one added test function (plus helpers) in `tests/api/test_api_entrypoint.py`; no production code, no generated files. Stop if the test finds a route that answers without a bearer: report it, do not edit `app.py` or `auth.py` (the Host allowlist stays in run 4b).

## Do

1. In `tests/api/test_api_entrypoint.py` add `test_entrypoint_app_refuses_every_route_without_a_bearer`, parametrised over an HS256 and a JWKS environment (invented values, `*.invalid`). Build the app the way `main` does, with the two calls `load_auth(environ)` then `build_app(stub_store, auth)` from `bureau.api.main` (prompt 01). The stub store records every call. Wrap the app in a plain `TestClient(app, base_url=...)`, never `with TestClient(app) as client:`: the context manager runs the lifespan, and `build_app` sets `close_store_on_shutdown=True`, so shutdown would record a `store.close()` call and break the zero-call assertion. This mirrors the shipped `_client` helper in `tests/api/test_auth_gate.py` (read only).
2. Enumerate `app.routes`. For each route send every method in `route.methods`; for `McpRoute`, which has no method set, send `GET`, `POST` and `DELETE`. Substitute `1` for each `{param}`. Add one unregistered path, `/v1/nope`.
3. Assertions (nothing relaxed except the HEAD rule):
   - the enumeration includes `/`, `/mcp`, `/openapi.json`, `/docs`, and at least 25 (path, method) pairs;
   - every pair answers 401 with body `{"error":"unauthorized"}` and header `www-authenticate: Bearer`, except `{("/v1/health", m) for m in health_route.methods}`, which answers 200 with exactly `{"status": "ok", "release": "manifold"}`;
   - the stub store records zero calls.
   - HEAD rule: Starlette adds `HEAD` to every plain `GET` route's method set and the HTTP client drops HEAD bodies. For a `HEAD` request assert status 401, `www-authenticate: Bearer` and an empty body (200 and an empty body if `HEAD` is ever in the health route's set). This is the only relaxation: no route, method or path is skipped or allowlisted beyond the health set, and every non-HEAD pair keeps the exact body assertion, the pair floor and the path list.
4. `/v1/webhooks/inbound` skips the bearer middleware by design but answers 401 itself because the entrypoint leaves the webhook secret null; the test must see 401 with the same body there (Drift F-4).

## Checkpoint (green before 03)

Seams under test: the entrypoint-built app's authentication boundary (`build_app` plus `BearerAuthMiddleware` default-deny over `app.routes`). Load `docs/conventions/tdd-seams.md` and mutation-verify before handoff (for example: build the app with `auth=None`, or add an exempt path, and confirm the test goes red).

```bash
uv run ruff check .
uv run mypy src ops tests
uv run pytest -v tests/api/test_api_entrypoint.py
uv run pytest -v
git diff --quiet main -- tests/api/test_mcp_and_e2e_build_review_cold.py tests/repositories/test_interview_store.py tests/worker/test_intake_guard_and_brief.py tests/services/test_intake_routing_unit.py tests/api/test_auth_off_by_default.py tests/api/test_auth_gate.py tests/api/test_auth_config.py tests/test_layering.py tests/schema/test_schema_catalog.py && echo guards-unchanged
```

All guard node ids in `00-index.md` "Guard tests" still pass and their files are unedited (AC-18, AC-19). The diff adds only to `tests/api/test_api_entrypoint.py` relative to prompt 01 (AC-20).
