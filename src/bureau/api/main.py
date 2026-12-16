"""Production API entrypoint: a loopback-only, bearer-gated Manifold API (R-1..R-3, D-1..D-4).

    BUREAU_DATABASE_URL=... BUREAU_AUTH_ISSUER=... BUREAU_AUTH_AUDIENCE=... \\
    BUREAU_JWT_SECRET=... .venv/bin/python -m bureau.api.main [--host 127.0.0.1] [--port 8000]

Refusal order: a non-loopback `--host` is refused before the environment is read at all; then
a missing database URL; then a missing, invalid or `open` auth configuration. Every refusal and
failure prints a fixed line to stderr, never a configured value or exception text. This module
is the only place that reads the environment; `create_app` never does (R-3).
"""

from __future__ import annotations

import argparse
import ipaddress
import logging
import os
import sys
from collections.abc import Callable, Mapping

import uvicorn
from fastapi import FastAPI

from bureau.api.app import create_app
from bureau.api.auth import AuthConfig
from bureau.exceptions import InvalidRequestError
from bureau.repositories import PostgresStore, Store

BIND_REFUSED_MESSAGE = "Refused: --host must be a loopback IP literal (127.x.x.x or ::1)."
DB_URL_REFUSED_MESSAGE = "Refused: BUREAU_DATABASE_URL is not set."
AUTH_REFUSED_MESSAGE = (
    "Refused: auth configuration is missing, invalid or open; "
    "Manifold never starts without a bearer check."
)
STORE_FAILED_MESSAGE = "Could not open the database ({name})."
ENV_DATABASE_URL = "BUREAU_DATABASE_URL"

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
_OPEN_MODE_REFUSED = "open mode is not served by the entrypoint"
_POOL_LOGGER = "psycopg.pool"


def is_loopback_literal(host: str) -> bool:
    """True only for `::1` exactly or a dotted-quad IPv4 loopback; everything else fails closed.

    `ipaddress.IPv4Address` already rejects `127.1`, leading-zero octets and hostnames, so
    `localhost`, zone-scoped, bracketed, expanded and IPv4-mapped IPv6 forms all land here false.
    """
    if host == "::1":
        return True
    try:
        return ipaddress.IPv4Address(host).is_loopback
    except ValueError:
        return False


def load_auth(environ: Mapping[str, str]) -> AuthConfig:
    """The configured `AuthConfig`; open mode and an invalid configuration both raise (D-2)."""
    config = AuthConfig.from_env(environ)
    if config is None:
        raise InvalidRequestError(_OPEN_MODE_REFUSED)
    return config


def build_app(store: Store, auth: AuthConfig) -> FastAPI:
    """The served app: bearer-gated, every optional collaborator at its default (R-1, R-15)."""
    return create_app(store, auth=auth, close_store_on_shutdown=True)


def open_store(dsn: str) -> Store:
    """The default store factory: build the pool, then prove it with one read (D-10 amended).

    `PostgresStore` opens its pool without waiting for a connection, so a bad or unreachable
    DSN never raises on construction; the round trip makes it raise here instead (after the
    pool's 30 s checkout timeout), and the half-built store is closed. The pool's retry
    warnings quote the conninfo error, which can carry DSN fragments, so its logger is
    silenced first; with no handler it would reach stderr via logging's last-resort handler.
    """
    pool_log = logging.getLogger(_POOL_LOGGER)
    if not any(isinstance(h, logging.NullHandler) for h in pool_log.handlers):
        pool_log.addHandler(logging.NullHandler())
    pool_log.propagate = False
    store = PostgresStore(dsn)
    try:
        store.get_routing_snapshot()
    except BaseException:
        store.close()
        raise
    return store


def _port(value: str) -> int:
    try:
        port = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("must be an integer from 1 to 65535") from None
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("must be an integer from 1 to 65535")
    return port


def main(
    argv: list[str] | None = None,
    environ: Mapping[str, str] | None = None,
    *,
    serve: Callable[..., None] = uvicorn.run,
    store_factory: Callable[[str], Store] = open_store,
) -> int:
    parser = argparse.ArgumentParser(description="Serve the Manifold API on a loopback address.")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=_port, default=DEFAULT_PORT)
    args = parser.parse_args(argv)
    host: str = args.host
    port: int = args.port

    # Before any environment read: a wide bind never gets as far as looking at secrets.
    if not is_loopback_literal(host):
        print(BIND_REFUSED_MESSAGE, file=sys.stderr)
        return 2

    env: Mapping[str, str] = environ if environ is not None else os.environ
    dsn = env.get(ENV_DATABASE_URL, "")
    if not dsn.strip():
        print(DB_URL_REFUSED_MESSAGE, file=sys.stderr)
        return 2

    try:
        auth = load_auth(env)
    except Exception:
        # Fail closed on any error; the message is fixed so no configured value is echoed.
        print(AUTH_REFUSED_MESSAGE, file=sys.stderr)
        return 2

    try:
        store = store_factory(dsn)
    except Exception as exc:
        # Class name only: a driver message can carry the DSN, host or password.
        print(STORE_FAILED_MESSAGE.format(name=type(exc).__name__), file=sys.stderr)
        return 1

    app = build_app(store, auth)
    serve(app, host=host, port=port)
    return 0


if __name__ == "__main__":
    sys.exit(main(environ=os.environ))
