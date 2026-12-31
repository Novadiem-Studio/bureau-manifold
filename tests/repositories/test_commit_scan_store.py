"""Commit scan store on Postgres 17 (run-local AC-3; campaign AC-10).

A scan and its surface and tag rows are written in one transaction, a repeat scan of the same
commit writes nothing, CHECK constraints refuse bad values, and the service role may only
select and insert.
"""

from __future__ import annotations

from typing import cast

import psycopg
import pytest

from bureau.exceptions import InvalidRequestError
from bureau.models import CommitScan, Run, SurfaceCode
from bureau.repositories.postgres import PostgresStore
from bureau.rules.coverage import ScannedCommit

pytestmark = pytest.mark.postgres

SHA_A = "a" * 40
SHA_B = "b" * 40
SHA_C = "c" * 40
TABLES = ("commit_scans", "commit_scan_surfaces", "commit_scan_tags")
COUNT_QUERIES = {
    "commit_scans": "select count(*) from bureau.commit_scans",
    "commit_scan_surfaces": "select count(*) from bureau.commit_scan_surfaces",
    "commit_scan_tags": "select count(*) from bureau.commit_scan_tags",
}


def _run(store: PostgresStore, slug: str = "20261229-lite-scan") -> Run:
    project = store.upsert_project(slug="atlas-service", github_repo="acme-org/atlas-service")
    return store.create_run(
        slug=slug,
        project_id=project.id,
        title="Scan storage",
        workflow="bureau-lite",
        enqueue=False,
    )


def _counts(dsn: str) -> dict[str, int]:
    out: dict[str, int] = {}
    with psycopg.connect(dsn) as conn:
        for table, query in COUNT_QUERIES.items():
            row = conn.execute(query).fetchone()
            assert row is not None
            out[table] = int(row[0])
    return out


def test_scan_is_stored_with_sorted_children(store: PostgresStore) -> None:
    run = _run(store)

    scan = store.record_commit_scan(
        run_id=run.id,
        commit_sha=SHA_A,
        surfaces=("S3", "S1"),
        risk_tags=("ba", "b_a", "b-a"),
    )

    assert scan.run_id == run.id and scan.commit_sha == SHA_A
    assert scan.surfaces == ("S1", "S3")
    assert scan.risk_tags == tuple(sorted(("ba", "b_a", "b-a")))
    assert scan.flagged
    assert store.list_commit_scans(run.id) == [scan]
    # The stored row satisfies the coverage rule's protocol.
    as_scanned: ScannedCommit = scan
    assert as_scanned.commit_sha == SHA_A


def test_unflagged_scan_has_no_children(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    run = _run(store)

    scan = store.record_commit_scan(run_id=run.id, commit_sha=SHA_A, surfaces=(), risk_tags=())

    assert scan.surfaces == () and scan.risk_tags == ()
    assert not scan.flagged
    assert _counts(migrated_db_urls["service"]) == {
        "commit_scans": 1,
        "commit_scan_surfaces": 0,
        "commit_scan_tags": 0,
    }


def test_repeat_scan_writes_nothing_and_returns_the_stored_scan(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    run = _run(store)
    first = store.record_commit_scan(
        run_id=run.id, commit_sha=SHA_A, surfaces=("S2",), risk_tags=("db-migrations",)
    )
    before = _counts(migrated_db_urls["service"])

    again = store.record_commit_scan(
        run_id=run.id, commit_sha=SHA_A, surfaces=("S4", "S5"), risk_tags=("other-tag",)
    )

    assert again == first
    assert again.surfaces == ("S2",) and again.risk_tags == ("db-migrations",)
    assert _counts(migrated_db_urls["service"]) == before
    assert store.list_commit_scans(run.id) == [first]


def test_list_is_one_run_by_id(store: PostgresStore) -> None:
    run = _run(store)
    other = _run(store, "20261229-lite-other")
    b = store.record_commit_scan(run_id=run.id, commit_sha=SHA_B, surfaces=(), risk_tags=())
    store.record_commit_scan(run_id=other.id, commit_sha=SHA_B, surfaces=("S1",), risk_tags=())
    a = store.record_commit_scan(
        run_id=run.id, commit_sha=SHA_A, surfaces=("S5",), risk_tags=("atlas-reports",)
    )

    scans = store.list_commit_scans(run.id)

    assert [s.commit_sha for s in scans] == [SHA_B, SHA_A]
    assert scans == [b, a]
    assert [s.id for s in scans] == sorted(s.id for s in scans)
    assert store.list_commit_scans(run.id + other.id + 1000) == []


@pytest.mark.parametrize(
    ("surfaces", "risk_tags"),
    [
        (("S1", "S9"), ("atlas-reports",)),
        (("S1",), ("atlas-reports", "Bad Tag")),
    ],
    ids=["bad-surface", "bad-tag"],
)
def test_failed_child_write_leaves_no_partial_scan(
    store: PostgresStore,
    migrated_db_urls: dict[str, str],
    surfaces: tuple[str, ...],
    risk_tags: tuple[str, ...],
) -> None:
    run = _run(store)
    empty = _counts(migrated_db_urls["service"])

    with pytest.raises(InvalidRequestError):
        store.record_commit_scan(
            run_id=run.id,
            commit_sha=SHA_C,
            surfaces=cast(tuple[SurfaceCode, ...], surfaces),
            risk_tags=risk_tags,
        )

    assert _counts(migrated_db_urls["service"]) == empty
    assert store.list_commit_scans(run.id) == []
    # No orphan scan row, so a correct retry of the same commit stores its children.
    retry: CommitScan = store.record_commit_scan(
        run_id=run.id, commit_sha=SHA_C, surfaces=("S1",), risk_tags=("atlas-reports",)
    )
    assert retry.surfaces == ("S1",) and retry.risk_tags == ("atlas-reports",)


@pytest.mark.parametrize("bad_sha", ["A" * 40, "a" * 39, "g" * 40, "a" * 41])
def test_bad_commit_sha_is_refused(
    store: PostgresStore, migrated_db_urls: dict[str, str], bad_sha: str
) -> None:
    run = _run(store)

    with pytest.raises(InvalidRequestError):
        store.record_commit_scan(run_id=run.id, commit_sha=bad_sha, surfaces=(), risk_tags=())

    assert _counts(migrated_db_urls["service"])["commit_scans"] == 0


def test_service_role_may_only_select_and_insert(migrated_db_urls: dict[str, str]) -> None:
    with psycopg.connect(migrated_db_urls["owner"]) as conn:
        for table in TABLES:
            grants = conn.execute(
                """
                select privilege_type
                  from information_schema.role_table_grants
                 where grantee = 'bureau_service'
                   and table_schema = 'bureau'
                   and table_name = %s
                """,
                (table,),
            ).fetchall()
            assert {str(p) for (p,) in grants} == {"SELECT", "INSERT"}, table

        seq = conn.execute(
            "select has_sequence_privilege("
            "'bureau_service', 'bureau.commit_scans_id_seq', 'USAGE'),"
            " has_sequence_privilege("
            "'bureau_service', 'bureau.commit_scans_id_seq', 'UPDATE')"
        ).fetchone()
        assert seq == (True, False)

        id_col = conn.execute(
            """
            select data_type, is_identity, identity_generation
              from information_schema.columns
             where table_schema = 'bureau'
               and table_name = 'commit_scans'
               and column_name = 'id'
            """
        ).fetchone()
        assert id_col == ("bigint", "YES", "ALWAYS")
