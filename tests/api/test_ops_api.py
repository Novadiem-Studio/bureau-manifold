"""Ops REST routes on Postgres (AC-7 REST half, AC-8 DB half, AC-15(a) DB half).

The app is built with an `AuthConfig` (every request carries a valid bearer token) and an
`HttpProbeClient` over a counting `httpx2.MockTransport`, so probe targets never touch the
network. Runs only with Postgres 17 (PR CI).
"""

from __future__ import annotations

from typing import Any

import httpx2
import psycopg
import pytest
from fastapi.testclient import TestClient

from bureau.api.app import create_app
from bureau.api.auth import AuthConfig
from bureau.models import CheckpointOption, HostMetrics, Run, TokenUsage
from bureau.providers.http_probe import HttpProbeClient
from bureau.repositories.postgres import PostgresStore
from tests.api._auth_tokens import bearer_headers

pytestmark = pytest.mark.postgres

BASE_URL = "https://api.thebureau.invalid"
STATUS_URL = "https://status.atlas-service.invalid/healthz"
LIVEZ_URL = "https://status.atlas-service.invalid/livez"
TARGET_BODY = "atlas-target-body-text-31f7"
# Passes the 0001 column check (`^https?://`), so only the service's URL rule can refuse it.
BAD_URL = "https://user:pw-5c2e@status.atlas-service.invalid/healthz"
AUTH = AuthConfig(
    issuer="https://issuer.thebureau.invalid",
    audience="bureau-manifold-tests",
    hs256_secret=b"atlas-test-secret-0123456789-abcdefgh",
)
HOST = HostMetrics(
    load_avg_1m=0.25,
    load_avg_5m=0.5,
    load_avg_15m=0.75,
    cpu_count=8,
    cgroup_memory_current_bytes=1048576,
    cgroup_memory_max_bytes=None,
    cgroup_cpu_quota_cores=2.0,
)
OPTIONS = (CheckpointOption(1, "approve", "Approve"), CheckpointOption(2, "hold", "Hold"))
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


class _Target:
    """Answers every probe with `status` and a body that must never come back to a caller."""

    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.requests: list[httpx2.Request] = []

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return httpx2.Response(self.status, text=TARGET_BODY)


def _client(
    store: PostgresStore, target: _Target, *, auth: AuthConfig | None = AUTH
) -> TestClient:
    app = create_app(
        store,
        probe_client=HttpProbeClient(transport=httpx2.MockTransport(target.handle)),
        host_reader=lambda: HOST,
        auth=auth,
    )
    headers = bearer_headers(auth) if auth is not None else None
    return TestClient(app, base_url=BASE_URL, headers=headers)


def _scalar(dsn: str, sql: str, params: tuple[object, ...] = ()) -> Any:
    with psycopg.connect(dsn) as conn:
        row = conn.execute(sql, params).fetchone()
    assert row is not None
    return row[0]


def _probe_rows(dsn: str) -> int:
    return int(_scalar(dsn, "select count(*) from bureau.health_probes"))


def _last(probe: dict[str, Any]) -> tuple[Any, ...]:
    return (
        probe["last_checked_at"],
        probe["last_outcome"],
        probe["last_status"],
        probe["last_latency_ms"],
        probe["last_error_class"],
    )


def _upsert(slug: str = "atlas-status", **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "slug": slug,
        "display_name": "Atlas status",
        "target_url": STATUS_URL,
    }
    body.update(overrides)
    return body


def test_probe_rest_lifecycle(store: PostgresStore, migrated_db_urls: dict[str, str]) -> None:
    owner = migrated_db_urls["owner"]
    target = _Target(200)
    client = _client(store, target)

    created = client.post("/v1/ops/probes", json=_upsert())
    assert created.status_code == 201, created.text
    probe = created.json()["probe"]
    assert (probe["slug"], probe["target_url"], probe["expected_status"], probe["enabled"]) == (
        "atlas-status",
        STATUS_URL,
        200,
        True,
    )
    assert _last(probe) == (None, None, None, None, None)
    disabled = client.post("/v1/ops/probes", json=_upsert("beacon-status", enabled=False))
    assert disabled.status_code == 201, disabled.text
    assert target.requests == []

    ran = client.post("/v1/ops/probes/run")
    assert ran.status_code == 200, ran.text
    assert len(target.requests) == 1  # the disabled probe is not fetched
    [run_probe] = ran.json()["probes"]
    assert run_probe["slug"] == "atlas-status"
    assert (run_probe["last_outcome"], run_probe["last_status"]) == ("up", 200)
    assert run_probe["last_checked_at"] is not None
    assert run_probe["last_latency_ms"] >= 0
    assert run_probe["last_error_class"] is None

    listed = client.get("/v1/ops/probes")
    assert listed.status_code == 200
    by_slug = {p["slug"]: p for p in listed.json()["probes"]}
    assert list(by_slug) == ["atlas-status", "beacon-status"]
    assert _last(by_slug["atlas-status"]) == _last(run_probe)
    assert _last(by_slug["beacon-status"]) == (None, None, None, None, None)

    # A rename keeps the latest result: same id, still one row for the slug.
    renamed = client.post("/v1/ops/probes", json=_upsert(display_name="Atlas status page"))
    assert renamed.status_code == 201, renamed.text
    assert renamed.json()["probe"]["id"] == probe["id"]
    assert renamed.json()["probe"]["display_name"] == "Atlas status page"
    assert _last(renamed.json()["probe"]) == _last(run_probe)
    assert _probe_rows(owner) == 2

    deleted = client.delete("/v1/ops/probes/atlas-status")
    assert (deleted.status_code, deleted.json()) == (200, {"deleted": True})
    again = client.delete("/v1/ops/probes/atlas-status")
    assert (again.status_code, again.content) == (404, b'{"error":"not_found"}')
    assert [p["slug"] for p in client.get("/v1/ops/probes").json()["probes"]] == [
        "beacon-status"
    ]
    assert _probe_rows(owner) == 1

    for resp in (created, disabled, ran, listed, renamed, deleted):
        assert TARGET_BODY not in resp.text


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"target_url": LIVEZ_URL}, id="url-change"),
        pytest.param({"expected_status": 204}, id="expected-status-change"),
    ],
)
def test_upsert_changing_what_is_checked_clears_the_latest_result(
    store: PostgresStore, migrated_db_urls: dict[str, str], change: dict[str, Any]
) -> None:
    target = _Target(503)
    client = _client(store, target)
    assert client.post("/v1/ops/probes", json=_upsert()).status_code == 201
    [checked] = client.post("/v1/ops/probes/run").json()["probes"]
    assert (checked["last_outcome"], checked["last_status"]) == ("down", 503)

    edited = client.post("/v1/ops/probes", json=_upsert(**change))
    assert edited.status_code == 201, edited.text
    assert edited.json()["probe"]["id"] == checked["id"]
    assert _last(edited.json()["probe"]) == (None, None, None, None, None)
    [listed] = client.get("/v1/ops/probes").json()["probes"]
    assert _last(listed) == (None, None, None, None, None)
    assert _probe_rows(migrated_db_urls["owner"]) == 1


def test_a_999_answer_is_recorded_as_an_error_not_a_constraint_failure(
    store: PostgresStore,
) -> None:
    client = _client(store, _Target(999))
    assert client.post("/v1/ops/probes", json=_upsert()).status_code == 201
    ran = client.post("/v1/ops/probes/run")
    assert ran.status_code == 200, ran.text
    [probe] = ran.json()["probes"]
    assert (probe["last_outcome"], probe["last_status"], probe["last_error_class"]) == (
        "error",
        None,
        "ProbeStatusOutOfRange",
    )


def test_bad_url_is_400_without_echo_and_writes_nothing(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    target = _Target()
    resp = _client(store, target).post("/v1/ops/probes", json=_upsert(target_url=BAD_URL))
    assert (resp.status_code, resp.content) == (400, b'{"error":"invalid_request"}')
    assert "5c2e" not in resp.text
    assert _probe_rows(migrated_db_urls["owner"]) == 0
    assert target.requests == []


def _run(store: PostgresStore, project_id: int, slug: str, *, enqueue: bool) -> Run:
    return store.create_run(
        slug=slug,
        project_id=project_id,
        title="Ops telemetry fixture",
        workflow="build-review-cold",
        enqueue=enqueue,
    )


def _finished_spawn(
    store: PostgresStore, owner: str, run_id: int, usage: TokenUsage, *, hours_ago: int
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
    with psycopg.connect(owner) as conn:
        conn.execute(
            "update bureau.spawns set started_at = now() - make_interval(hours => %s),"
            " ended_at = now() - make_interval(hours => %s) where id = %s",
            (hours_ago, max(hours_ago - 1, 0), spawn.id),
        )


def test_telemetry_reports_seeded_counts_and_the_host(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    owner = migrated_db_urls["owner"]
    project = store.upsert_project(slug="atlas-service", github_repo="acme-org/atlas-service")

    live_run = _run(store, project.id, "20261207-tele-live-lease", enqueue=True)
    live = store.claim_next_job(worker_id="tele-worker-live", lease_seconds=600)
    assert live is not None and live.run_id == live_run.id

    expired_run = _run(store, project.id, "20261207-tele-expired-lease", enqueue=True)
    expired = store.claim_next_job(worker_id="tele-worker-dead", lease_seconds=600)
    assert expired is not None and expired.run_id == expired_run.id
    with psycopg.connect(owner) as conn:
        conn.execute(
            "update bureau.worker_jobs set lease_expires_at = now() - interval '5 minutes'"
            " where id = %s",
            (expired.job_id,),
        )

    pending_run = _run(store, project.id, "20261207-tele-pending", enqueue=True)
    for question in ("Ship it?", "And this?"):
        store.create_checkpoint(
            run_id=pending_run.id, kind="routine", question=question, options=OPTIONS
        )

    spawn_run = _run(store, project.id, "20261207-tele-spawns", enqueue=False)
    store.start_spawn(
        run_id=spawn_run.id,
        role="systemsmith",
        host="claude",
        configured_model="opus",
        actual_model="opus",
        attempt_no=1,
    )
    _finished_spawn(store, owner, spawn_run.id, RECENT_USAGE, hours_ago=2)
    _finished_spawn(store, owner, spawn_run.id, OLD_USAGE, hours_ago=30)

    resp = _client(store, _Target()).get("/v1/ops/telemetry")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "queue": {"pending_jobs": 1, "active_leases": 1, "open_checkpoints": 2, "open_spawns": 1},
        "tokens_24h": {
            "turns": 3,
            "input_tokens": 1100,
            "cache_create_tokens": 220,
            "cache_read_tokens": 33000,
            "output_tokens": 440,
            "advisor_tokens": 55,
        },
        "host": {
            "load_avg_1m": 0.25,
            "load_avg_5m": 0.5,
            "load_avg_15m": 0.75,
            "cpu_count": 8,
            "cgroup_memory_current_bytes": 1048576,
            "cgroup_memory_max_bytes": None,
            "cgroup_cpu_quota_cores": 2.0,
        },
    }


def test_open_mode_leaves_a_seeded_probe_untouched_and_fetches_nothing(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    owner = migrated_db_urls["owner"]
    seeded = store.upsert_health_probe(
        slug="atlas-status",
        display_name="Atlas status",
        target_url=STATUS_URL,
        expected_status=200,
        enabled=True,
    )
    target = _Target()
    client = _client(store, target, auth=None)

    changed = client.post("/v1/ops/probes", json=_upsert(target_url=LIVEZ_URL))
    assert (changed.status_code, changed.content) == (403, b'{"error":"probes_disabled"}')
    ran = client.post("/v1/ops/probes/run")
    assert (ran.status_code, ran.content) == (403, b'{"error":"probes_disabled"}')

    assert target.requests == []
    assert _probe_rows(owner) == 1
    [stored] = store.list_health_probes()
    assert stored.id == seeded.id
    assert stored.target_url == STATUS_URL
    assert (
        stored.last_checked_at,
        stored.last_outcome,
        stored.last_status,
        stored.last_latency_ms,
        stored.last_error_class,
    ) == (None, None, None, None, None)

    listed = client.get("/v1/ops/probes")
    assert listed.status_code == 200
    assert [p["target_url"] for p in listed.json()["probes"]] == [STATUS_URL]
    missing = client.delete("/v1/ops/probes/never-existed")
    assert (missing.status_code, missing.content) == (404, b'{"error":"not_found"}')
    assert client.get("/v1/ops/telemetry").status_code == 200
    assert target.requests == []
    assert _probe_rows(owner) == 1

