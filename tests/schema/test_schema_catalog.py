"""Postgres 17 catalog and migration runner verification (AC-1).

Verifies against live `pg_catalog` and `ops.migrate`:
1. Zero SQL functions, procedures, triggers, or views exist in schema `bureau`.
2. Every single-column `id` primary key in `bureau` is `bigint GENERATED ALWAYS AS IDENTITY`.
3. `commands.raw_payload` is the sole `json`/`jsonb` column in `bureau`.
4. `ops.migrate` refuses superuser logins, transaction statements, and checksum drift.
"""

from __future__ import annotations

import io
import re
from pathlib import Path

import psycopg
import pytest

from ops import migrate

pytestmark = pytest.mark.postgres


def test_bureau_schema_has_zero_functions_triggers_or_views(
    migrated_db_urls: dict[str, str],
) -> None:
    with psycopg.connect(migrated_db_urls["owner"]) as conn:
        routines = conn.execute(
            """
            select p.proname
              from pg_proc p
              join pg_namespace n on n.oid = p.pronamespace
             where n.nspname = 'bureau'
            """
        ).fetchall()
        assert routines == []

        triggers = conn.execute(
            """
            select t.tgname
              from pg_trigger t
              join pg_class c on c.oid = t.tgrelid
              join pg_namespace n on n.oid = c.relnamespace
             where n.nspname = 'bureau'
               and not t.tgisinternal
            """
        ).fetchall()
        assert triggers == []

        views = conn.execute(
            """
            select c.relname
              from pg_class c
              join pg_namespace n on n.oid = c.relnamespace
             where n.nspname = 'bureau'
               and c.relkind in ('v', 'm')
            """
        ).fetchall()
        assert views == []

    # Static check: migrations/*.sql must never contain procedural DO blocks
    do_block_re = re.compile(r"(^|;)\s*do\s+(\$|language\b)", re.IGNORECASE | re.MULTILINE)
    for sql_file in sorted(migrate.MIGRATIONS_DIR.glob("*.sql")):
        text = sql_file.read_text(encoding="utf-8")
        assert do_block_re.search(text) is None, f"{sql_file.name} contains a forbidden DO block"


def test_identity_primary_keys_and_no_searchable_jsonb(
    migrated_db_urls: dict[str, str],
) -> None:
    with psycopg.connect(migrated_db_urls["owner"]) as conn:
        id_cols = conn.execute(
            """
            select table_name, data_type, is_identity, identity_generation
              from information_schema.columns
             where table_schema = 'bureau'
               and column_name = 'id'
             order by table_name
            """
        ).fetchall()
        assert len(id_cols) >= 12
        for table_name, data_type, is_identity, identity_gen in id_cols:
            assert data_type == "bigint", f"{table_name}.id must be bigint"
            assert is_identity == "YES", f"{table_name}.id must be identity"
            assert identity_gen == "ALWAYS", f"{table_name}.id must be GENERATED ALWAYS"

        json_cols = conn.execute(
            """
            select table_name, column_name, data_type
              from information_schema.columns
             where table_schema = 'bureau'
               and data_type in ('json', 'jsonb')
             order by table_name, column_name
            """
        ).fetchall()
        assert json_cols == [("commands", "raw_payload", "jsonb")]


def test_webhook_deliveries_is_unique_keyed_and_insert_only_for_the_service(
    migrated_db_urls: dict[str, str],
) -> None:
    with psycopg.connect(migrated_db_urls["owner"]) as conn:
        indexes = conn.execute(
            """
            select indexdef
              from pg_indexes
             where schemaname = 'bureau'
               and tablename = 'webhook_deliveries'
            """
        ).fetchall()
        assert any(
            "UNIQUE INDEX" in str(defn) and "(delivery_key)" in str(defn) for (defn,) in indexes
        ), indexes

        id_col = conn.execute(
            """
            select data_type, is_identity, identity_generation
              from information_schema.columns
             where table_schema = 'bureau'
               and table_name = 'webhook_deliveries'
               and column_name = 'id'
            """
        ).fetchone()
        assert id_col == ("bigint", "YES", "ALWAYS")

        grants = conn.execute(
            """
            select privilege_type
              from information_schema.role_table_grants
             where grantee = 'bureau_service'
               and table_schema = 'bureau'
               and table_name = 'webhook_deliveries'
            """
        ).fetchall()
        assert {str(p) for (p,) in grants} == {"SELECT", "INSERT"}

        seq_usage = conn.execute(
            "select has_sequence_privilege("
            "'bureau_service', 'bureau.webhook_deliveries_id_seq', 'USAGE')"
        ).fetchone()
        assert seq_usage == (True,)


def test_health_probes_carry_the_latest_result_columns(
    migrated_db_urls: dict[str, str],
) -> None:
    with psycopg.connect(migrated_db_urls["owner"]) as conn:
        rows = conn.execute(
            """
            select column_name, data_type, is_nullable
              from information_schema.columns
             where table_schema = 'bureau'
               and table_name = 'health_probes'
               and starts_with(column_name, 'last_')
            """
        ).fetchall()
        # 0004's telemetry indexes, as pg_get_indexdef renders them on Postgres 17.
        spawn_indexes: dict[str, str] = dict(
            conn.execute(
                """
                select indexname, indexdef
                  from pg_indexes
                 where schemaname = 'bureau'
                   and tablename = 'spawns'
                   and indexname in ('spawns_started_at_idx', 'spawns_open_idx')
                """
            ).fetchall()
        )
    assert spawn_indexes == {
        "spawns_started_at_idx": (
            "CREATE INDEX spawns_started_at_idx ON bureau.spawns USING btree (started_at)"
        ),
        "spawns_open_idx": (
            "CREATE INDEX spawns_open_idx ON bureau.spawns USING btree (id)"
            " WHERE (status = 'started'::text)"
        ),
    }
    assert {(str(n), str(t), str(nl)) for n, t, nl in rows} == {
        ("last_checked_at", "timestamp with time zone", "YES"),
        ("last_outcome", "text", "YES"),
        ("last_status", "integer", "YES"),
        ("last_latency_ms", "integer", "YES"),
        ("last_error_class", "text", "YES"),
    }


def test_migration_runner_refuses_superuser_and_checksum_tampering(
    migrated_db_urls: dict[str, str],
    tmp_path: Path,
) -> None:
    files = migrate.load_migrations(migrate.MIGRATIONS_DIR)

    # 1. Superuser refusal
    super_buf = io.StringIO()
    with psycopg.connect(migrated_db_urls["superuser"]) as super_conn:
        rc = migrate.run(super_conn, files, super_buf)
    assert rc == 1
    assert "superuser" in super_buf.getvalue()

    # 2. Idempotent re-run as bureau_owner succeeds cleanly
    idem_buf = io.StringIO()
    with psycopg.connect(migrated_db_urls["owner"]) as owner_conn:
        rc = migrate.run(owner_conn, files, idem_buf)
    assert rc == 0
    assert "Nothing to apply" in idem_buf.getvalue()

    # 3. Checksum drift on an applied migration is refused
    tampered_dir = tmp_path / "migrations"
    tampered_dir.mkdir()
    src_sql = (migrate.MIGRATIONS_DIR / "0001_initial.sql").read_text(encoding="utf-8")
    (tampered_dir / "0001_initial.sql").write_text(src_sql + "\n-- drift\n", encoding="utf-8")
    tampered_files = migrate.load_migrations(tampered_dir)
    drift_buf = io.StringIO()
    with psycopg.connect(migrated_db_urls["owner"]) as owner_conn:
        rc = migrate.run(owner_conn, tampered_files, drift_buf)
    assert rc == 1
    assert "checksum differs" in drift_buf.getvalue()

    # 4. Top-level transaction statement in migration file is refused at load time
    bad_dir = tmp_path / "bad_migrations"
    bad_dir.mkdir()
    (bad_dir / "0001_bad.sql").write_text("BEGIN;\nSELECT 1;\nCOMMIT;\n", encoding="utf-8")
    with pytest.raises(migrate.MigrationError, match="BEGIN"):
        migrate.load_migrations(bad_dir)
