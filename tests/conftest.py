"""Shared pytest fixtures for Bureau: Manifold (2.0).

Postgres integration tests create an isolated fresh database per test, bootstrap non-superuser
`bureau_owner` and `bureau_service` login roles, run `ops.migrate` as `bureau_owner`, and yield a
`PostgresStore` connected strictly as `bureau_service` (proving runtime GRANTs work without
superuser privileges).
"""

from __future__ import annotations

import io
import os
import secrets
from collections.abc import Iterator
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest

from bureau.repositories.postgres import PostgresStore
from ops import migrate

DEFAULT_ADMIN_DSN = "postgresql://postgres:postgres@127.0.0.1:55432/postgres"


def _dsn_with_db_and_user(base_dsn: str, *, db_name: str, user: str, password: str) -> str:
    parts = urlsplit(base_dsn)
    host = parts.hostname or "127.0.0.1"
    port = f":{parts.port}" if parts.port else ""
    netloc = f"{user}:{password}@{host}{port}"
    return urlunsplit((parts.scheme, netloc, f"/{db_name}", parts.query, parts.fragment))


@pytest.fixture(scope="session")
def pg_admin_dsn() -> str:
    dsn = os.environ.get("BUREAU_TEST_ADMIN_DATABASE_URL", DEFAULT_ADMIN_DSN)
    try:
        with psycopg.connect(dsn, connect_timeout=3) as conn:
            conn.execute("select 1")
    except psycopg.Error as exc:
        if os.environ.get("CI"):
            pytest.fail(f"Postgres 17 test server unavailable on CI ({type(exc).__name__})")
        pytest.skip(f"Postgres 17 test server unavailable ({type(exc).__name__})")
    return dsn


@pytest.fixture()
def migrated_db_urls(pg_admin_dsn: str) -> Iterator[dict[str, str]]:
    """Provision a fresh test DB, run `ops.migrate` as `bureau_owner`, and tear down."""
    suffix = secrets.token_hex(6)
    db_name = f"bureau_test_{suffix}"
    owner_pw = "owner_test_pw"
    service_pw = "service_test_pw"

    with psycopg.connect(pg_admin_dsn, autocommit=True) as admin_conn:
        for role, pw in (("bureau_owner", owner_pw), ("bureau_service", service_pw)):
            exists = admin_conn.execute(
                "select 1 from pg_roles where rolname = %s", (role,)
            ).fetchone()
            if exists is None:
                admin_conn.execute(
                    f"create role {role} login password '{pw}'"
                    " nosuperuser nobypassrls nocreaterole nocreatedb noreplication"
                )
            else:
                admin_conn.execute(f"alter role {role} with password '{pw}'")

        admin_conn.execute(f"create database {db_name} owner bureau_owner")
        admin_conn.execute(f"revoke all on database {db_name} from public")
        admin_conn.execute(f"grant connect on database {db_name} to bureau_owner, bureau_service")

    owner_dsn = _dsn_with_db_and_user(
        pg_admin_dsn, db_name=db_name, user="bureau_owner", password=owner_pw
    )
    service_dsn = _dsn_with_db_and_user(
        pg_admin_dsn, db_name=db_name, user="bureau_service", password=service_pw
    )
    superuser_db_dsn = _dsn_with_db_and_user(
        pg_admin_dsn, db_name=db_name, user="postgres", password="postgres"
    )

    files = migrate.load_migrations(migrate.MIGRATIONS_DIR)
    buf = io.StringIO()
    with psycopg.connect(owner_dsn) as owner_conn:
        rc = migrate.run(owner_conn, files, buf)
    assert rc == 0, f"migration failed: {buf.getvalue()}"

    try:
        yield {
            "db_name": db_name,
            "owner": owner_dsn,
            "service": service_dsn,
            "superuser": superuser_db_dsn,
        }
    finally:
        with psycopg.connect(pg_admin_dsn, autocommit=True) as admin_conn:
            admin_conn.execute(
                "select pg_terminate_backend(pid) from pg_stat_activity"
                " where datname = %s and pid <> pg_backend_pid()",
                (db_name,),
            )
            admin_conn.execute(f"drop database if exists {db_name}")


@pytest.fixture()
def store(migrated_db_urls: dict[str, str]) -> Iterator[PostgresStore]:
    pg_store = PostgresStore(migrated_db_urls["service"], min_size=1, max_size=6)
    try:
        yield pg_store
    finally:
        pg_store.close()
