"""Health probe CRUD and the ops snapshot through the store (AC-7 store half, AC-8 DB half)."""

from __future__ import annotations

from dataclasses import fields
from typing import Any

import psycopg
import pytest

from bureau.models import CheckpointOption, HealthProbe, Run, TokenUsage
from bureau.repositories.postgres import PostgresStore

pytestmark = pytest.mark.postgres

STATUS_URL = "https://status.atlas-service.invalid/healthz"
OPTIONS = (CheckpointOption(1, "approve", "Approve"), CheckpointOption(2, "hold", "Hold"))
# Distinct nonzero counts per field, so a swapped or dropped column changes the sum.
RECENT_USAGE = TokenUsage(
    turns=3,
    input_tokens=1100,
    cache_create_tokens=220,
    cache_read_tokens=33000,
    output_tokens=440,
    advisor_tokens=55,
)
OLD_USAGE = TokenUsage(
    turns=7,
    input_tokens=9000,
    cache_create_tokens=800,
    cache_read_tokens=70000,
    output_tokens=600,
    advisor_tokens=50,
)


def _sql(dsn: str, query: str, params: tuple[object, ...] = ()) -> None:
    with psycopg.connect(dsn) as conn:
        conn.execute(query, params)


def _probe_rows(dsn: str) -> int:
    with psycopg.connect(dsn) as conn:
        row = conn.execute("select count(*) from bureau.health_probes").fetchone()
    assert row is not None
    return int(row[0])


def test_upsert_twice_keeps_one_row_and_updates_it(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    first = store.upsert_health_probe(
        slug="atlas-status",
        display_name="Atlas status",
        target_url=STATUS_URL,
        expected_status=200,
        enabled=True,
    )
    assert first.last_checked_at is None and first.last_outcome is None
    _record_full_result(store, first.id)

    second = store.upsert_health_probe(
        slug="atlas-status",
        display_name="Atlas status page",
        target_url="https://status.atlas-service.invalid/livez",
        expected_status=204,
        enabled=False,
    )
    assert second.id == first.id
    assert second.created_at == first.created_at
    assert second.display_name == "Atlas status page"
    assert second.target_url == "https://status.atlas-service.invalid/livez"
    assert second.expected_status == 204
    assert second.enabled is False
    # A new URL and expected status make the old result stale: every last_* is cleared.
    assert _last(second) == (None, None, None, None, None)
    assert _probe_rows(migrated_db_urls["owner"]) == 1


def _record_full_result(store: PostgresStore, probe_id: int) -> None:
    # Every last_* column non-null, so a reset that misses one column shows.
    # Both callers create the probe on STATUS_URL with expected status 200.
    store.record_probe_result(
        probe_id,
        checked_url=STATUS_URL,
        checked_expected_status=200,
        outcome="down",
        status=503,
        latency_ms=41,
        error_class="HTTPStatusError",
    )


def _last(probe: HealthProbe) -> tuple[object, ...]:
    return (
        probe.last_checked_at,
        probe.last_outcome,
        probe.last_status,
        probe.last_latency_ms,
        probe.last_error_class,
    )


LIVEZ_URL = "https://status.atlas-service.invalid/livez"


@pytest.mark.parametrize(
    ("display_name", "target_url", "expected_status", "enabled", "kept"),
    [
        pytest.param("Atlas status page", STATUS_URL, 200, True, True, id="display-name-keeps"),
        pytest.param("Atlas status", STATUS_URL, 200, False, True, id="enabled-keeps"),
        pytest.param("Renamed", STATUS_URL, 200, False, True, id="both-keep"),
        pytest.param("Atlas status", STATUS_URL, 200, True, True, id="identical-repost-keeps"),
        pytest.param("Atlas status", LIVEZ_URL, 200, True, False, id="url-clears"),
        pytest.param("Atlas status", STATUS_URL, 204, True, False, id="expected-status-clears"),
    ],
)
def test_upsert_keeps_or_clears_the_latest_result(
    store: PostgresStore,
    display_name: str,
    target_url: str,
    expected_status: int,
    enabled: bool,
    kept: bool,
) -> None:
    first = store.upsert_health_probe(
        slug="atlas-status",
        display_name="Atlas status",
        target_url=STATUS_URL,
        expected_status=200,
        enabled=True,
    )
    _record_full_result(store, first.id)
    (recorded,) = store.list_health_probes()
    assert recorded.last_checked_at is not None

    edited = store.upsert_health_probe(
        slug="atlas-status",
        display_name=display_name,
        target_url=target_url,
        expected_status=expected_status,
        enabled=enabled,
    )

    assert edited.id == first.id
    if kept:
        assert _last(edited) == _last(recorded)
    else:
        assert _last(edited) == (None, None, None, None, None)


def test_list_orders_by_slug_and_filters_enabled(store: PostgresStore) -> None:
    for slug, enabled in (("cobalt", True), ("atlas", False), ("beacon", True)):
        store.upsert_health_probe(
            slug=slug,
            display_name=slug.title(),
            target_url=f"https://{slug}.atlas-service.invalid/healthz",
            expected_status=200,
            enabled=enabled,
        )

    assert [p.slug for p in store.list_health_probes()] == ["atlas", "beacon", "cobalt"]
    assert [p.slug for p in store.list_health_probes(enabled_only=True)] == ["beacon", "cobalt"]
    assert [p.slug for p in store.list_health_probes(limit=2)] == ["atlas", "beacon"]


def test_delete_reports_whether_a_row_went(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    for slug in ("atlas", "beacon"):
        store.upsert_health_probe(
            slug=slug,
            display_name=slug.title(),
            target_url=STATUS_URL,
            expected_status=200,
            enabled=True,
        )

    assert store.delete_health_probe("atlas") is True
    assert store.delete_health_probe("atlas") is False
    assert store.delete_health_probe("never-existed") is False
    assert [p.slug for p in store.list_health_probes()] == ["beacon"]
    assert _probe_rows(migrated_db_urls["owner"]) == 1


def test_record_probe_result_round_trip(store: PostgresStore) -> None:
    up = store.upsert_health_probe(
        slug="atlas", display_name="Atlas", target_url=STATUS_URL, expected_status=200, enabled=True
    )
    down = store.upsert_health_probe(
        slug="beacon",
        display_name="Beacon",
        target_url=STATUS_URL,
        expected_status=200,
        enabled=True,
    )

    checked: dict[str, Any] = {"checked_url": STATUS_URL, "checked_expected_status": 200}
    store.record_probe_result(
        up.id, **checked, outcome="up", status=200, latency_ms=12, error_class=None
    )
    store.record_probe_result(
        down.id,
        **checked,
        outcome="error",
        status=None,
        latency_ms=None,
        error_class="ConnectTimeout",
    )
    # A probe deleted mid-run: zero rows updated, no error.
    store.record_probe_result(
        down.id + 1000, **checked, outcome="down", status=503, latency_ms=5, error_class=None
    )

    by_slug = {p.slug: p for p in store.list_health_probes()}
    atlas, beacon = by_slug["atlas"], by_slug["beacon"]
    assert (atlas.last_outcome, atlas.last_status, atlas.last_latency_ms) == ("up", 200, 12)
    assert atlas.last_error_class is None
    assert atlas.last_checked_at is not None
    assert (beacon.last_outcome, beacon.last_status, beacon.last_latency_ms) == (
        "error",
        None,
        None,
    )
    assert beacon.last_error_class == "ConnectTimeout"
    assert beacon.last_checked_at is not None


@pytest.mark.parametrize(
    ("edit", "checked_url", "checked_status", "lands"),
    [
        pytest.param({"target_url": LIVEZ_URL}, STATUS_URL, 200, False, id="url-edited-mid-run"),
        pytest.param({"expected_status": 204}, STATUS_URL, 200, False, id="status-edited-mid-run"),
        pytest.param({"target_url": LIVEZ_URL}, LIVEZ_URL, 200, True, id="checked-the-new-url"),
        pytest.param({}, STATUS_URL, 200, True, id="unedited"),
    ],
)
def test_a_result_lands_only_on_the_target_it_checked(
    store: PostgresStore,
    edit: dict[str, Any],
    checked_url: str,
    checked_status: int,
    lands: bool,
) -> None:
    base: dict[str, Any] = {
        "slug": "atlas",
        "display_name": "Atlas",
        "target_url": STATUS_URL,
        "expected_status": 200,
        "enabled": True,
    }
    probe = store.upsert_health_probe(**base)
    store.upsert_health_probe(**{**base, **edit})

    store.record_probe_result(
        probe.id,
        checked_url=checked_url,
        checked_expected_status=checked_status,
        outcome="up",
        status=200,
        latency_ms=12,
        error_class=None,
    )

    (stored,) = store.list_health_probes()
    if lands:
        assert (stored.last_outcome, stored.last_status, stored.last_latency_ms) == ("up", 200, 12)
        assert stored.last_checked_at is not None
    else:
        assert _last(stored) == (None, None, None, None, None)


def _run(store: PostgresStore, project_id: int, slug: str, *, enqueue: bool) -> Run:
    return store.create_run(
        slug=slug,
        project_id=project_id,
        title="Ops snapshot fixture",
        workflow="build-review-cold",
        enqueue=enqueue,
    )


def _finished_spawn(
    store: PostgresStore,
    owner_dsn: str,
    run_id: int,
    usage: TokenUsage,
    *,
    started_hours_ago: int,
    ended_hours_ago: int,
) -> None:
    spawn = store.start_spawn(
        run_id=run_id,
        role="mage",
        host="claude",
        configured_model="sonnet",
        actual_model="sonnet",
        attempt_no=1,
    )
    store.finish_spawn(spawn.id, status="complete", usage=usage)
    _sql(
        owner_dsn,
        "update bureau.spawns set started_at = now() - make_interval(hours => %s),"
        " ended_at = now() - make_interval(hours => %s) where id = %s",
        (started_hours_ago, ended_hours_ago, spawn.id),
    )


def test_ops_snapshot_counts_and_24_hour_tokens(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    owner = migrated_db_urls["owner"]
    assert store.get_ops_snapshot().pending_jobs == 0

    project = store.upsert_project(slug="atlas-service", github_repo="acme-org/atlas-service")
    # One run per job state: `worker_jobs_active_run_idx` allows one active job per run.
    # `claim_next_job` takes the lowest pending id, so each claim leases the run just created.
    live_run = _run(store, project.id, "20261207-ops-live-lease", enqueue=True)
    live = store.claim_next_job(worker_id="ops-worker-live", lease_seconds=600)
    assert live is not None and live.run_id == live_run.id

    expired_run = _run(store, project.id, "20261207-ops-expired-lease", enqueue=True)
    expired = store.claim_next_job(worker_id="ops-worker-dead", lease_seconds=600)
    assert expired is not None and expired.run_id == expired_run.id
    _sql(
        owner,
        "update bureau.worker_jobs set lease_expires_at = now() - interval '5 minutes'"
        " where id = %s",
        (expired.job_id,),
    )

    done_run = _run(store, project.id, "20261207-ops-done-job", enqueue=True)
    done = store.claim_next_job(worker_id="ops-worker-done", lease_seconds=600)
    assert done is not None and done.run_id == done_run.id
    assert store.complete_job(done.job_id, worker_id="ops-worker-done", requeue_unprocessed=False)

    pending_run = _run(store, project.id, "20261207-ops-pending", enqueue=True)

    first = store.create_checkpoint(
        run_id=pending_run.id, kind="routine", question="Ship it?", options=OPTIONS
    )
    store.create_checkpoint(
        run_id=pending_run.id, kind="routine", question="And this?", options=OPTIONS
    )
    resolved = store.create_checkpoint(
        run_id=live_run.id, kind="routine", question="Already settled?", options=OPTIONS
    )
    _sql(
        owner,
        "update bureau.checkpoints set status = 'resolved', resolved_at = now() where id = %s",
        (resolved.id,),
    )
    assert first.status == "open"

    spawn_run = _run(store, project.id, "20261207-ops-spawns", enqueue=False)
    store.start_spawn(
        run_id=spawn_run.id,
        role="systemsmith",
        host="claude",
        configured_model="opus",
        actual_model="opus",
        attempt_no=1,
    )
    _finished_spawn(
        store, owner, spawn_run.id, RECENT_USAGE, started_hours_ago=2, ended_hours_ago=1
    )
    # Started 30 hours ago but ended inside the window: the window is keyed on started_at, so a
    # window keyed on ended_at would count it and go red.
    _finished_spawn(
        store, owner, spawn_run.id, OLD_USAGE, started_hours_ago=30, ended_hours_ago=1
    )

    snapshot = store.get_ops_snapshot()

    assert snapshot.pending_jobs == 1
    assert snapshot.active_leases == 1
    assert snapshot.open_checkpoints == 2
    assert snapshot.open_spawns == 1
    assert snapshot.tokens_24h == RECENT_USAGE
    # sum() over bigint is numeric in Postgres; the snapshot hands callers plain ints.
    for value in (
        snapshot.pending_jobs,
        snapshot.active_leases,
        snapshot.open_checkpoints,
        snapshot.open_spawns,
        *(getattr(snapshot.tokens_24h, f.name) for f in fields(TokenUsage)),
    ):
        assert type(value) is int
