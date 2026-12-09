"""Probe routes in open mode and with an `AuthConfig` (AC-15(a) unit half, AC-15(b) C2b half).

Open mode is exactly `create_app(..., auth=None)`. The probe upsert and the probe run refuse
with 403 `{"error":"probes_disabled"}` before body validation, any store call or any fetch;
listing, delete and telemetry stay open. With an `AuthConfig` passed, every request carries a
valid bearer token; both then answer and the run fetches once per enabled probe.

Every case uses a recording stub store and a counting `httpx2.MockTransport`; nothing leaves
the process and no database is needed.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, cast

import httpx2
import pytest
from fastapi.testclient import TestClient

from bureau.api.app import create_app
from bureau.api.auth import AuthConfig
from bureau.models import HealthProbe, HostMetrics, OpsSnapshot, ProbeOutcome, TokenUsage
from bureau.providers.http_probe import HttpProbeClient
from bureau.repositories.protocols import Store
from tests.api._auth_tokens import bearer_headers

BASE_URL = "https://api.thebureau.invalid"
STATUS_URL = "https://status.atlas-service.invalid/healthz"
LIVEZ_URL = "https://status.atlas-service.invalid/livez"
NOW = datetime(2026, 12, 7, tzinfo=UTC)
PROBES_DISABLED = b'{"error":"probes_disabled"}'
AUTH = AuthConfig(
    issuer="https://issuer.thebureau.invalid",
    audience="bureau-manifold-tests",
    hs256_secret=b"atlas-test-secret-0123456789-abcdefgh",
)
HOST = HostMetrics(
    load_avg_1m=0.5,
    load_avg_5m=0.4,
    load_avg_15m=0.3,
    cpu_count=4,
    cgroup_memory_current_bytes=1048576,
    cgroup_memory_max_bytes=None,
    cgroup_cpu_quota_cores=2.0,
)


def _probe(probe_id: int, slug: str, *, url: str = STATUS_URL, enabled: bool = True) -> HealthProbe:
    return HealthProbe(
        id=probe_id,
        slug=slug,
        display_name=slug.title(),
        target_url=url,
        expected_status=200,
        enabled=enabled,
        created_at=NOW,
        last_checked_at=None,
        last_outcome=None,
        last_status=None,
        last_latency_ms=None,
        last_error_class=None,
    )


class _StubStore:
    """In-memory probes that records every store call, reads included."""

    def __init__(self, probes: tuple[HealthProbe, ...] = ()) -> None:
        self.probes = {p.slug: p for p in probes}
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def upsert_health_probe(self, **kwargs: Any) -> HealthProbe:
        self.calls.append(("upsert_health_probe", kwargs))
        existing = self.probes.get(kwargs["slug"])
        probe = replace(
            existing or _probe(len(self.probes) + 1, kwargs["slug"]),
            display_name=kwargs["display_name"],
            target_url=kwargs["target_url"],
            expected_status=kwargs["expected_status"],
            enabled=kwargs["enabled"],
        )
        self.probes[probe.slug] = probe
        return probe

    def list_health_probes(
        self, *, enabled_only: bool = False, limit: int = 200
    ) -> list[HealthProbe]:
        self.calls.append(("list_health_probes", {"enabled_only": enabled_only, "limit": limit}))
        rows = sorted(self.probes.values(), key=lambda p: p.slug)
        return [p for p in rows if p.enabled or not enabled_only][:limit]

    def delete_health_probe(self, slug: str) -> bool:
        self.calls.append(("delete_health_probe", {"slug": slug}))
        return self.probes.pop(slug, None) is not None

    def record_probe_result(
        self,
        probe_id: int,
        *,
        checked_url: str,
        checked_expected_status: int,
        outcome: ProbeOutcome,
        status: int | None,
        latency_ms: int | None,
        error_class: str | None,
    ) -> None:
        self.calls.append(("record_probe_result", {"probe_id": probe_id, "outcome": outcome}))
        for slug, p in self.probes.items():
            if (p.id, p.target_url, p.expected_status) == (
                probe_id,
                checked_url,
                checked_expected_status,
            ):
                self.probes[slug] = replace(
                    p,
                    last_checked_at=NOW,
                    last_outcome=outcome,
                    last_status=status,
                    last_latency_ms=latency_ms,
                    last_error_class=error_class,
                )

    def get_ops_snapshot(self) -> OpsSnapshot:
        self.calls.append(("get_ops_snapshot", {}))
        return OpsSnapshot(
            pending_jobs=1,
            active_leases=0,
            open_checkpoints=2,
            open_spawns=0,
            tokens_24h=TokenUsage(turns=3),
        )

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]


class _CountingTransport:
    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.transport = httpx2.MockTransport(self._handle)

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return httpx2.Response(200, text="atlas target body text")


def _client(
    stub: _StubStore, counter: _CountingTransport, *, auth: AuthConfig | None
) -> TestClient:
    # Safe: the routes under test reach only the Store methods `_StubStore` implements; any
    # other call fails loudly with AttributeError (a 500 the status asserts would catch).
    app = create_app(
        cast(Store, stub),
        probe_client=HttpProbeClient(transport=counter.transport),
        host_reader=lambda: HOST,
        auth=auth,
    )
    headers = bearer_headers(auth) if auth is not None else None
    return TestClient(app, base_url=BASE_URL, headers=headers)


def _upsert(slug: str = "atlas", url: str = STATUS_URL) -> dict[str, Any]:
    return {"slug": slug, "display_name": "Atlas status", "target_url": url}


@pytest.mark.parametrize(
    ("seeded", "body"),
    [
        pytest.param((), _upsert(), id="create"),
        pytest.param((_probe(1, "atlas"),), _upsert(url=LIVEZ_URL), id="url-change"),
        pytest.param((), {"slug": "atlas"}, id="schema-invalid-json"),
        pytest.param(
            (), {"slug": "atlas", "zz_extra": 1, "target_url": 7}, id="extra-and-bad-type"
        ),
    ],
)
def test_open_mode_upsert_is_403_with_no_store_call_and_no_fetch(
    seeded: tuple[HealthProbe, ...], body: dict[str, Any]
) -> None:
    stub, counter = _StubStore(seeded), _CountingTransport()
    resp = _client(stub, counter, auth=None).post("/v1/ops/probes", json=body)
    assert (resp.status_code, resp.content) == (403, PROBES_DISABLED)
    assert "www-authenticate" not in resp.headers
    assert stub.calls == []
    assert counter.requests == []
    assert {p.slug: p.target_url for p in stub.probes.values()} == {
        p.slug: p.target_url for p in seeded
    }


def test_open_mode_run_is_403_with_no_store_call_and_no_fetch() -> None:
    stub, counter = _StubStore((_probe(1, "atlas"), _probe(2, "beacon"))), _CountingTransport()
    resp = _client(stub, counter, auth=None).post("/v1/ops/probes/run")
    assert (resp.status_code, resp.content) == (403, PROBES_DISABLED)
    assert stub.calls == []
    assert counter.requests == []


def test_open_mode_non_json_upsert_is_422_with_no_store_call_and_no_fetch() -> None:
    # FastAPI decodes a JSON body before it solves dependencies; the 422 body is prompt 07's.
    stub, counter = _StubStore(), _CountingTransport()
    resp = _client(stub, counter, auth=None).post(
        "/v1/ops/probes", content=b"{not json", headers={"content-type": "application/json"}
    )
    assert resp.status_code == 422
    assert stub.calls == []
    assert counter.requests == []


def test_open_mode_list_delete_and_telemetry_still_answer() -> None:
    stub, counter = _StubStore((_probe(1, "atlas"),)), _CountingTransport()
    client = _client(stub, counter, auth=None)

    listed = client.get("/v1/ops/probes")
    assert listed.status_code == 200
    assert [p["slug"] for p in listed.json()["probes"]] == ["atlas"]

    missing = client.delete("/v1/ops/probes/never-existed")
    assert (missing.status_code, missing.content) == (404, b'{"error":"not_found"}')
    deleted = client.delete("/v1/ops/probes/atlas")
    assert (deleted.status_code, deleted.json()) == (200, {"deleted": True})

    telemetry = client.get("/v1/ops/telemetry")
    assert telemetry.status_code == 200
    assert telemetry.json() == {
        "queue": {"pending_jobs": 1, "active_leases": 0, "open_checkpoints": 2, "open_spawns": 0},
        "tokens_24h": {
            "turns": 3,
            "input_tokens": 0,
            "cache_create_tokens": 0,
            "cache_read_tokens": 0,
            "output_tokens": 0,
            "advisor_tokens": 0,
        },
        "host": {
            "load_avg_1m": 0.5,
            "load_avg_5m": 0.4,
            "load_avg_15m": 0.3,
            "cpu_count": 4,
            "cgroup_memory_current_bytes": 1048576,
            "cgroup_memory_max_bytes": None,
            "cgroup_cpu_quota_cores": 2.0,
        },
    }
    assert counter.requests == []


def test_with_auth_config_upsert_and_run_fetch_once_per_enabled_probe() -> None:
    stub = _StubStore((_probe(1, "beacon", enabled=False),))
    counter = _CountingTransport()
    client = _client(stub, counter, auth=AUTH)

    created = client.post("/v1/ops/probes", json=_upsert("atlas"))
    assert created.status_code == 201, created.text
    assert created.json()["probe"]["target_url"] == STATUS_URL
    second = client.post("/v1/ops/probes", json=_upsert("cobalt"))
    assert second.status_code == 201, second.text
    assert counter.requests == []

    ran = client.post("/v1/ops/probes/run")
    assert ran.status_code == 200, ran.text
    # atlas and cobalt are enabled, beacon is not: two fetches, one per enabled probe.
    assert len(counter.requests) == 2
    assert sorted(str(r.url) for r in counter.requests) == [STATUS_URL, STATUS_URL]
    probes = ran.json()["probes"]
    assert [(p["slug"], p["last_outcome"], p["last_status"]) for p in probes] == [
        ("atlas", "up", 200),
        ("cobalt", "up", 200),
    ]
    assert "atlas target body text" not in ran.text


@pytest.mark.parametrize(
    ("limit", "status"),
    [
        pytest.param(0, 422, id="zero"),
        pytest.param(1, 200, id="one"),
        pytest.param(200, 200, id="two-hundred"),
        pytest.param(201, 422, id="two-hundred-one"),
    ],
)
def test_list_limit_is_bounded_to_1_through_200(limit: int, status: int) -> None:
    stub, counter = _StubStore((_probe(1, "atlas"), _probe(2, "beacon"))), _CountingTransport()
    resp = _client(stub, counter, auth=None).get("/v1/ops/probes", params={"limit": limit})
    assert resp.status_code == status
    if status == 200:
        assert stub.calls == [("list_health_probes", {"enabled_only": False, "limit": limit})]
        assert len(resp.json()["probes"]) == min(limit, 2)
    else:
        assert stub.calls == []


def test_list_limit_defaults_to_200() -> None:
    stub, counter = _StubStore(), _CountingTransport()
    resp = _client(stub, counter, auth=None).get("/v1/ops/probes")
    assert (resp.status_code, resp.json()) == (200, {"probes": []})
    assert stub.calls == [("list_health_probes", {"enabled_only": False, "limit": 200})]
