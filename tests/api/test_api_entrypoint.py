"""`bureau.api.main`: loopback-only, bearer-gated entrypoint (AC-1, AC-2, AC-3, AC-5, AC-24 API).

Pure unit: `serve` and `store_factory` are injected, so no port is bound and no pool opens.
"""

from __future__ import annotations

import ast
import logging
import re
import subprocess
import sys
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any, cast

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.routing import Route

from bureau.api.auth import (
    ENV_AUTH_AUDIENCE,
    ENV_AUTH_ISSUER,
    ENV_AUTH_MODE,
    ENV_JWKS_URL,
    ENV_JWT_SECRET,
    EXEMPT_PATHS,
    BearerAuthMiddleware,
)
from bureau.api.main import (
    AUTH_REFUSED_MESSAGE,
    BIND_REFUSED_MESSAGE,
    DB_URL_REFUSED_MESSAGE,
    ENV_DATABASE_URL,
    build_app,
    is_loopback_literal,
    load_auth,
    main,
)
from bureau.api.mcp_server.gate import McpRoute
from bureau.repositories import Store
from tests.api._auth_tokens import AUDIENCE, HS_SECRET, ISSUER, JWKS_URL

REPO_ROOT = Path(__file__).resolve().parents[2]
APP_SOURCE = REPO_ROOT / "src" / "bureau" / "api" / "app.py"

DSN = "postgresql://atlas:atlas-pass-canary@db.atlas-service.invalid/bureau"
HS_ENV: dict[str, str] = {
    ENV_DATABASE_URL: DSN,
    ENV_AUTH_ISSUER: ISSUER,
    ENV_AUTH_AUDIENCE: AUDIENCE,
    ENV_JWT_SECRET: HS_SECRET.decode("ascii"),
}
SHORT_SECRET = "s" * 31


class _SpyEnviron(Mapping[str, str]):
    """A mapping that records every read, so a test can assert none happened."""

    def __init__(self, data: Mapping[str, str]) -> None:
        self._data = dict(data)
        self.reads: list[str] = []

    def __getitem__(self, key: str) -> str:
        self.reads.append(f"getitem:{key}")
        return self._data[key]

    def __iter__(self) -> Iterator[str]:
        self.reads.append("iter")
        return iter(self._data)

    def __len__(self) -> int:
        self.reads.append("len")
        return len(self._data)

    def __contains__(self, key: object) -> bool:
        self.reads.append(f"contains:{key}")
        return key in self._data

    def get(self, key: str, default: Any = None) -> Any:
        self.reads.append(f"get:{key}")
        return self._data.get(key, default)


class _Recorder:
    """Stands in for both `serve` and `store_factory`, recording each call."""

    def __init__(self) -> None:
        self.serve_calls: list[tuple[Any, dict[str, Any]]] = []
        self.factory_calls: list[str] = []
        self.store = cast(Store, object())

    def serve(self, app: Any, **kwargs: Any) -> None:
        self.serve_calls.append((app, kwargs))

    def factory(self, dsn: str) -> Store:
        self.factory_calls.append(dsn)
        return self.store


def _run(
    argv: list[str], environ: Mapping[str, str], recorder: _Recorder
) -> int:
    return main(argv, environ, serve=recorder.serve, store_factory=recorder.factory)


def _assert_no_env_value_shown(text: str, environ: Mapping[str, str]) -> None:
    # The mode value `open` is skipped: the fixed refusal names open mode as a word.
    for key, value in environ.items():
        if value.strip() and key != ENV_AUTH_MODE:
            assert value not in text


AUTH_CASES: dict[str, dict[str, str]] = {
    "no_auth_variable": {},
    "open_mode": {ENV_AUTH_MODE: "open"},
    "open_plus_issuer": {ENV_AUTH_MODE: "open", ENV_AUTH_ISSUER: ISSUER},
    "open_plus_secret": {ENV_AUTH_MODE: "open", ENV_JWT_SECRET: HS_SECRET.decode("ascii")},
    "hs256_secret_31_bytes": {
        ENV_AUTH_ISSUER: ISSUER,
        ENV_AUTH_AUDIENCE: AUDIENCE,
        ENV_JWT_SECRET: SHORT_SECRET,
    },
    "secret_and_jwks_both_set": {
        ENV_AUTH_ISSUER: ISSUER,
        ENV_AUTH_AUDIENCE: AUDIENCE,
        ENV_JWT_SECRET: HS_SECRET.decode("ascii"),
        ENV_JWKS_URL: JWKS_URL,
    },
    "http_jwks_url": {
        ENV_AUTH_ISSUER: ISSUER,
        ENV_AUTH_AUDIENCE: AUDIENCE,
        ENV_JWKS_URL: "http://idp-7f3a.thebureau.invalid/.well-known/jwks.json",
    },
    "issuer_missing": {
        ENV_AUTH_AUDIENCE: AUDIENCE,
        ENV_JWT_SECRET: HS_SECRET.decode("ascii"),
    },
}


@pytest.mark.parametrize("auth_env", list(AUTH_CASES.values()), ids=list(AUTH_CASES))
def test_refuses_without_a_usable_auth_config(
    auth_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    environ = {ENV_DATABASE_URL: DSN, **auth_env}
    recorder = _Recorder()

    assert _run([], environ, recorder) == 2

    out, err = capsys.readouterr()
    assert err == AUTH_REFUSED_MESSAGE + "\n"
    assert out == ""
    assert recorder.factory_calls == []
    assert recorder.serve_calls == []
    _assert_no_env_value_shown(out + err, environ)


REFUSED_HOSTS = [
    "0.0.0.0",  # noqa: S104 - a refused test input, never bound
    "::",
    "192.0.2.10",
    "localhost",
    "LOCALHOST",
    "api.atlas-service.invalid",
    "",
    "[::1]",
    "::ffff:127.0.0.1",
    "::1%lo0",
    "0:0:0:0:0:0:0:1",
    "127.1",
    "127.000.000.001",
]


@pytest.mark.parametrize("host", REFUSED_HOSTS)
def test_refuses_a_non_loopback_bind(host: str, capsys: pytest.CaptureFixture[str]) -> None:
    spy = _SpyEnviron(HS_ENV)
    recorder = _Recorder()

    assert _run(["--host", host], spy, recorder) == 2

    out, err = capsys.readouterr()
    assert err == BIND_REFUSED_MESSAGE + "\n"
    assert out == ""
    assert spy.reads == []
    assert recorder.factory_calls == []
    assert recorder.serve_calls == []
    assert is_loopback_literal(host) is False


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.2", "::1"])
def test_accepts_loopback_literals(host: str, capsys: pytest.CaptureFixture[str]) -> None:
    recorder = _Recorder()

    assert _run(["--host", host], HS_ENV, recorder) == 0

    assert capsys.readouterr().err == ""
    assert len(recorder.serve_calls) == 1
    assert recorder.serve_calls[0][1]["host"] == host
    assert is_loopback_literal(host) is True


def test_serves_an_authenticated_app_on_the_given_loopback_address(
    capsys: pytest.CaptureFixture[str],
) -> None:
    recorder = _Recorder()

    assert _run(["--host", "127.0.0.2", "--port", "8123"], HS_ENV, recorder) == 0

    assert recorder.factory_calls == [DSN]
    assert len(recorder.serve_calls) == 1
    app, kwargs = recorder.serve_calls[0]
    assert kwargs == {"host": "127.0.0.2", "port": 8123}
    assert isinstance(app, FastAPI)
    installed: list[object] = [m.cls for m in app.user_middleware]
    assert BearerAuthMiddleware in installed
    out, err = capsys.readouterr()
    assert out == "" and err == ""


def test_default_bind_is_loopback_port_8000() -> None:
    recorder = _Recorder()

    assert _run([], HS_ENV, recorder) == 0

    assert recorder.serve_calls[0][1] == {"host": "127.0.0.1", "port": 8000}


@pytest.mark.parametrize("port", ["0", "65536", "-1", "eighty"])
def test_out_of_range_port_exits_2_through_argparse(port: str) -> None:
    recorder = _Recorder()
    spy = _SpyEnviron(HS_ENV)

    with pytest.raises(SystemExit) as raised:
        _run(["--port", port], spy, recorder)

    assert raised.value.code == 2
    assert spy.reads == []
    assert recorder.factory_calls == [] and recorder.serve_calls == []


@pytest.mark.parametrize("dsn", [None, "", "   "], ids=["unset", "empty", "blank"])
def test_refuses_without_database_url(
    dsn: str | None, capsys: pytest.CaptureFixture[str]
) -> None:
    environ = {k: v for k, v in HS_ENV.items() if k != ENV_DATABASE_URL}
    if dsn is not None:
        environ[ENV_DATABASE_URL] = dsn
    recorder = _Recorder()

    assert _run([], environ, recorder) == 2

    out, err = capsys.readouterr()
    assert err == DB_URL_REFUSED_MESSAGE + "\n"
    assert out == ""
    assert recorder.factory_calls == [] and recorder.serve_calls == []
    _assert_no_env_value_shown(out + err, environ)


def test_store_factory_error_prints_class_name_only(capsys: pytest.CaptureFixture[str]) -> None:
    recorder = _Recorder()

    def failing_factory(dsn: str) -> Store:
        raise psycopg.ProgrammingError(
            "bad conninfo password=leak-canary host=db.atlas-service.invalid"
        )

    code = main([], HS_ENV, serve=recorder.serve, store_factory=failing_factory)

    assert code == 1
    out, err = capsys.readouterr()
    assert err == "Could not open the database (ProgrammingError).\n"
    for leaked in ("leak-canary", "db.atlas-service.invalid", "Traceback"):
        assert leaked not in out and leaked not in err
    assert recorder.serve_calls == []


@pytest.fixture()
def _pool_logger_restored() -> Iterator[None]:
    """`open_store` silences `psycopg.pool` process-wide; undo it so other tests see its logs."""
    pool_log = logging.getLogger("psycopg.pool")
    handlers, propagate = list(pool_log.handlers), pool_log.propagate
    try:
        yield
    finally:
        pool_log.handlers[:] = handlers
        pool_log.propagate = propagate


# Fails conninfo parsing with no network; psycopg's error quotes the stray token.
MALFORMED_DSN = "host=db.atlas-service.invalid leak-canary"


@pytest.mark.usefixtures("_pool_logger_restored")
def test_default_store_factory_refuses_a_malformed_dsn_without_leaking_it(
    capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    recorder = _Recorder()
    environ = {**HS_ENV, ENV_DATABASE_URL: MALFORMED_DSN}

    # Real default factory: the pool never raises on construction, only the round trip does.
    code = main([], environ, serve=recorder.serve)

    assert code == 1
    out, err = capsys.readouterr()
    assert err == "Could not open the database (StorageUnavailableError).\n"
    assert out == ""
    logged = caplog.text + "".join(str(r.args) for r in caplog.records)
    for fragment in ("leak-canary", "db.atlas-service.invalid", "connection info"):
        assert fragment not in out and fragment not in err and fragment not in logged
    assert recorder.serve_calls == []


@pytest.mark.postgres
@pytest.mark.usefixtures("_pool_logger_restored")
def test_default_store_factory_serves_against_a_migrated_database(
    migrated_db_urls: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    served: list[dict[str, Any]] = []

    def serve(app: FastAPI, **kwargs: Any) -> None:
        # Startup and shutdown run the lifespan, which closes the store's pool.
        with TestClient(app):
            served.append(kwargs)

    environ = {**HS_ENV, ENV_DATABASE_URL: migrated_db_urls["service"]}

    assert main([], environ, serve=serve) == 0

    assert served == [{"host": "127.0.0.1", "port": 8000}]
    assert capsys.readouterr().err == ""


_ENV_NAMES = frozenset({"environ", "getenv", "environb", "getenvb"})


def test_app_factory_reads_no_environment() -> None:
    tree = ast.parse(APP_SOURCE.read_text(encoding="utf-8"), filename=str(APP_SOURCE))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in _ENV_NAMES:
            found.append(f"line {node.lineno}: .{node.attr}")
        elif isinstance(node, ast.Name) and node.id in _ENV_NAMES:
            found.append(f"line {node.lineno}: {node.id}")
        elif isinstance(node, ast.ImportFrom) and node.module == "os":
            names = {alias.name for alias in node.names}
            if names & _ENV_NAMES:
                found.append(f"line {node.lineno}: from os import {sorted(names & _ENV_NAMES)}")
    assert found == []


def test_module_entrypoint_refuses_with_an_empty_environment() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "bureau.api.main"],
        cwd=REPO_ROOT,
        env={},
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 2
    assert result.stderr == DB_URL_REFUSED_MESSAGE + "\n"
    assert result.stdout == ""


# --- AC-4: the entrypoint-built app refuses every route without a bearer -------------------

GATE_BASE_URL = "https://api.thebureau.invalid"
UNAUTHORIZED_BODY = b'{"error":"unauthorized"}'
HEALTH_PATH = "/v1/health"
UNREGISTERED_PATH = "/v1/nope"
MCP_METHODS = ("GET", "POST", "DELETE")
REQUIRED_PATHS = frozenset({"/", "/mcp", "/openapi.json", "/docs"})
MIN_PAIRS = 25
JWKS_ENV: dict[str, str] = {
    ENV_DATABASE_URL: DSN,
    ENV_AUTH_ISSUER: ISSUER,
    ENV_AUTH_AUDIENCE: AUDIENCE,
    ENV_JWKS_URL: JWKS_URL,
}
_PATH_PARAM = re.compile(r"\{[^}]+\}")


class _RecordingStore:
    """Records every store method call by name; any attribute is a callable that logs itself.

    Trade-off: every attribute appears present, which catches any store call for the zero-call
    check, but a `getattr(store, "x", None)` branch in `create_app` would take the present path.
    """

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name: str) -> Callable[..., None]:
        def record(*_args: Any, **_kwargs: Any) -> None:
            self.calls.append(name)

        return record


def _route_pairs(app: FastAPI) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for route in app.routes:
        # Anything that is not an http Route (a Mount, a WebSocketRoute) fails here, so a new
        # kind of route can never be skipped silently.
        assert isinstance(route, Route), f"unenumerated route type {type(route).__name__}"
        path = _PATH_PARAM.sub("1", route.path)
        methods = MCP_METHODS if isinstance(route, McpRoute) else sorted(route.methods or ())
        assert methods, f"route {route.path} has no methods"
        pairs.extend((path, method) for method in methods)
    pairs.extend((UNREGISTERED_PATH, method) for method in ("GET", "POST"))
    return pairs


@pytest.mark.parametrize("environ", [HS_ENV, JWKS_ENV], ids=["hs256", "jwks"])
def test_entrypoint_app_refuses_every_route_without_a_bearer(environ: dict[str, str]) -> None:
    store = _RecordingStore()
    app = build_app(cast(Store, store), load_auth(environ))
    health_route = next(r for r in app.routes if isinstance(r, Route) and r.path == HEALTH_PATH)
    health_pairs = {(HEALTH_PATH, m) for m in health_route.methods or ()}
    assert health_pairs, "the health route lost its methods"
    # No `with`: the context manager runs the lifespan, whose shutdown calls `store.close()`.
    client = TestClient(app, base_url=GATE_BASE_URL)

    pairs = _route_pairs(app)
    assert {path for path, _ in pairs} >= REQUIRED_PATHS
    assert len(pairs) >= MIN_PAIRS

    for path, method in pairs:
        body = b"{}" if method == "POST" else None
        resp = client.request(
            method, path, content=body, headers={"content-type": "application/json"}
        )
        where = f"{method} {path}"
        if (path, method) in health_pairs:
            assert resp.status_code == 200, where
            if method == "HEAD":
                assert resp.content == b"", where
            else:
                assert resp.json() == {"status": "ok", "release": "manifold"}, where
            continue
        assert resp.status_code == 401, where
        assert resp.headers["www-authenticate"] == "Bearer", where
        if method == "HEAD":
            # The only relaxation: the HTTP client drops a HEAD response's body.
            assert resp.content == b"", where
        else:
            assert resp.content == UNAUTHORIZED_BODY, where

    assert store.calls == []


SWEEP_METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE")
HEALTH_BODY = {"status": "ok", "release": "manifold"}


@pytest.mark.parametrize("environ", [HS_ENV, JWKS_ENV], ids=["hs256", "jwks"])
def test_exempt_paths_answer_no_other_method_without_a_bearer(environ: dict[str, str]) -> None:
    # AC-4 sends only declared methods; this sweeps every method over the bearer-exempt paths,
    # so a handler added later under an exempt path with another method cannot run bare.
    store = _RecordingStore()
    app = build_app(cast(Store, store), load_auth(environ))
    # No `with`: the context manager runs the lifespan, whose shutdown calls `store.close()`.
    client = TestClient(app, base_url=GATE_BASE_URL)
    assert EXEMPT_PATHS, "nothing to sweep"

    for path in sorted(EXEMPT_PATHS):
        for method in SWEEP_METHODS:
            body = b"{}" if method == "POST" else None
            resp = client.request(
                method, path, content=body, headers={"content-type": "application/json"}
            )
            where = f"{method} {path}"
            if (path, method) == (HEALTH_PATH, "GET"):
                assert resp.status_code == 200, where
                assert resp.json() == HEALTH_BODY, where
            elif resp.status_code == 405:
                continue
            else:
                assert resp.status_code == 401, where
                assert resp.headers["www-authenticate"] == "Bearer", where
                expected = b"" if method == "HEAD" else UNAUTHORIZED_BODY
                assert resp.content == expected, where

    assert store.calls == []
