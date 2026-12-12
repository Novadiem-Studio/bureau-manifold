"""Probe client, probe runs and host metrics without a database (AC-7 and AC-8 unit halves).

- `HttpProbeClient.check` over `httpx2.MockTransport`: one GET, no redirect follow, the body
  never read, a transport exception reduced to its class name.
- `run_probes` over a recording stub store: one writer thread, error class normalisation, the
  out-of-range status guard, and the run deadline with a late result that never writes.
- `read_host_metrics` over a fake cgroup root.

Nothing leaves the process.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import httpx2
import pytest

from bureau.exceptions import InvalidRequestError, NotFoundError
from bureau.models import HealthProbe, ProbeOutcome
from bureau.providers.host_metrics import read_host_metrics
from bureau.providers.http_probe import HttpProbeClient, ProbeObservation
from bureau.repositories.protocols import Store
from bureau.rules.probes import PROBE_DEADLINE_ERROR_CLASS
from bureau.services import ops

STATUS_URL = "https://status.atlas-service.invalid/healthz"
SLOW_URL = "https://slow.atlas-service.invalid/healthz"
NOW = datetime(2026, 12, 7, tzinfo=UTC)
LAST_ERROR_CLASS = r"^[A-Za-z_][A-Za-z0-9_]{0,63}$"


def _probe(
    probe_id: int, slug: str, *, url: str = STATUS_URL, expected_status: int = 200
) -> HealthProbe:
    return HealthProbe(
        id=probe_id,
        slug=slug,
        display_name=slug.title(),
        target_url=url,
        expected_status=expected_status,
        enabled=True,
        created_at=NOW,
        last_checked_at=None,
        last_outcome=None,
        last_status=None,
        last_latency_ms=None,
        last_error_class=None,
    )


class _RecordingStore:
    """Serves fixed probes and logs every `record_probe_result` with the writing thread."""

    def __init__(self, *probes: HealthProbe) -> None:
        self.probes = list(probes)
        self.list_calls: list[dict[str, Any]] = []
        self.results: list[dict[str, Any]] = []
        self.deleted: list[str] = []
        self.upserts: list[dict[str, Any]] = []

    def upsert_health_probe(self, **kwargs: Any) -> HealthProbe:
        self.upserts.append(kwargs)
        return _probe(1, kwargs["slug"], url=kwargs["target_url"])

    def list_health_probes(
        self, *, enabled_only: bool = False, limit: int = 200
    ) -> list[HealthProbe]:
        self.list_calls.append({"enabled_only": enabled_only, "limit": limit})
        return list(self.probes)

    def delete_health_probe(self, slug: str) -> bool:
        self.deleted.append(slug)
        return any(p.slug == slug for p in self.probes)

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
        self.results.append(
            {
                "probe_id": probe_id,
                "checked": (checked_url, checked_expected_status),
                "outcome": outcome,
                "status": status,
                "latency_ms": latency_ms,
                "error_class": error_class,
                "thread": threading.get_ident(),
            }
        )

    def result_for(self, probe_id: int) -> dict[str, Any]:
        [result] = [r for r in self.results if r["probe_id"] == probe_id]
        return result


def _store(stub: _RecordingStore) -> Store:
    # Safe: the ops service functions under test reach only the methods implemented here.
    return cast(Store, stub)


# --- HttpProbeClient ---------------------------------------------------------------------------


class _WatchedBody(httpx2.SyncByteStream):
    """A response body that notes whether anyone iterated it."""

    def __init__(self) -> None:
        self.read = False

    def __iter__(self) -> Iterator[bytes]:
        self.read = True
        yield b"atlas target body text"


class _Target:
    def __init__(self, status: int, headers: dict[str, str] | None = None) -> None:
        self.status = status
        self.headers = headers or {}
        self.body = _WatchedBody()
        self.requests: list[httpx2.Request] = []

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return httpx2.Response(self.status, headers=self.headers, stream=self.body)

    def client(self) -> HttpProbeClient:
        return HttpProbeClient(transport=httpx2.MockTransport(self.handle))


def test_probe_client_200_is_up_with_one_get_and_no_body_read() -> None:
    target = _Target(200)
    obs = target.client().check(STATUS_URL)
    assert (obs.status, obs.error_class) == (200, None)
    assert obs.latency_ms >= 0
    [request] = target.requests
    assert (request.method, str(request.url)) == ("GET", STATUS_URL)
    assert request.headers["user-agent"] == "bureau-manifold-probe"
    assert target.body.read is False

    store = _RecordingStore(_probe(1, "atlas"))
    ops.run_probes(_store(store), target.client())
    assert (store.result_for(1)["outcome"], store.result_for(1)["status"]) == ("up", 200)


def test_probe_client_does_not_follow_a_redirect() -> None:
    target = _Target(301, {"location": "https://elsewhere.atlas-service.invalid/"})
    store = _RecordingStore(_probe(1, "atlas", expected_status=200))
    ops.run_probes(_store(store), target.client())
    result = store.result_for(1)
    assert (result["outcome"], result["status"], result["error_class"]) == ("down", 301, None)
    assert len(target.requests) == 1
    assert target.body.read is False


def test_probe_client_maps_a_connect_timeout_to_its_class_name() -> None:
    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectTimeout("connect timed out to a secret place", request=request)

    client = HttpProbeClient(transport=httpx2.MockTransport(refuse))
    obs = client.check(STATUS_URL)
    assert (obs.status, obs.error_class) == (None, "ConnectTimeout")

    store = _RecordingStore(_probe(1, "atlas"))
    ops.run_probes(_store(store), client)
    result = store.result_for(1)
    assert (result["outcome"], result["status"], result["error_class"]) == (
        "error",
        None,
        "ConnectTimeout",
    )


# --- run_probes --------------------------------------------------------------------------------

# A 100-character exception class name, far past the 64-character column check.
_LONG_NAME = "Atlas" + "VeryLong" * 11 + "Timeout"
_LongNamedError = type(_LONG_NAME, (Exception,), {})


class _RaisingClient:
    def check(self, url: str) -> ProbeObservation:
        raise _LongNamedError("upstream said something private")


class _FixedClient:
    def __init__(self, status: int) -> None:
        self.status = status

    def check(self, url: str) -> ProbeObservation:
        return ProbeObservation(status=self.status, latency_ms=7, error_class=None)


def test_a_client_that_raises_a_long_named_exception_still_finishes_the_run() -> None:
    assert len(_LONG_NAME) == 100
    store = _RecordingStore(_probe(1, "atlas"), _probe(2, "beacon"))
    ops.run_probes(_store(store), _RaisingClient())
    assert len(store.results) == 2
    for result in store.results:
        assert (result["outcome"], result["status"]) == ("error", None)
        assert result["error_class"] == _LONG_NAME[:64]
        assert len(result["error_class"]) == 64
        assert result["latency_ms"] >= 0


@pytest.mark.parametrize(
    ("status", "outcome", "recorded_status", "error_class"),
    [
        pytest.param(999, "error", None, "ProbeStatusOutOfRange", id="999"),
        pytest.param(600, "error", None, "ProbeStatusOutOfRange", id="600"),
        pytest.param(599, "down", 599, None, id="599"),
        pytest.param(100, "down", 100, None, id="100"),
    ],
)
def test_a_status_outside_100_to_599_is_recorded_as_an_error(
    status: int, outcome: str, recorded_status: int | None, error_class: str | None
) -> None:
    store = _RecordingStore(_probe(1, "atlas"))
    ops.run_probes(_store(store), _FixedClient(status))
    result = store.result_for(1)
    assert (result["outcome"], result["status"], result["error_class"]) == (
        outcome,
        recorded_status,
        error_class,
    )


def test_a_999_answer_over_the_wire_is_recorded_as_an_error() -> None:
    # h11 accepts any three-digit status; the column check accepts only 100..599.
    store = _RecordingStore(_probe(1, "atlas"))
    ops.run_probes(_store(store), _Target(999).client())
    result = store.result_for(1)
    assert (result["outcome"], result["status"], result["error_class"]) == (
        "error",
        None,
        "ProbeStatusOutOfRange",
    )


class _BlockingClient:
    """Answers 200 at once except for `SLOW_URL`, which blocks until `release` is set."""

    def __init__(self) -> None:
        self.release = threading.Event()
        self.slow_returning = threading.Event()

    def check(self, url: str) -> ProbeObservation:
        if url == SLOW_URL:
            # Bounded, so a broken deadline fails the test instead of hanging it.
            self.release.wait(timeout=5)
            self.slow_returning.set()
            return ProbeObservation(status=200, latency_ms=9999, error_class=None)
        return ProbeObservation(status=200, latency_ms=3, error_class=None)


def test_run_deadline_records_unfinished_checks_and_late_results_never_write() -> None:
    fast, slow = _probe(1, "atlas"), _probe(2, "beacon", url=SLOW_URL)
    store = _RecordingStore(fast, slow)
    client = _BlockingClient()
    try:
        started = time.monotonic()
        ops.run_probes(_store(store), client, deadline_s=0.2)
        elapsed = time.monotonic() - started
    finally:
        client.release.set()

    assert elapsed < 2
    assert (store.result_for(1)["outcome"], store.result_for(1)["status"]) == ("up", 200)
    late = store.result_for(2)
    assert (late["outcome"], late["status"], late["error_class"]) == (
        "error",
        None,
        PROBE_DEADLINE_ERROR_CLASS,
    )
    # Elapsed milliseconds at the 0.2 s deadline, not the stub's own latency (9999).
    assert 150 <= late["latency_ms"] < 2000
    # Every write came from the calling thread, never a pool thread.
    assert {r["thread"] for r in store.results} == {threading.get_ident()}

    # Let the blocked check finish, then make sure its result never reached the store.
    assert client.slow_returning.wait(timeout=5)
    time.sleep(0.05)
    assert [r["probe_id"] for r in store.results].count(2) == 1


class _GateClient:
    """Every check blocks on one shared event; counts the checks started and returned."""

    def __init__(self) -> None:
        self.release = threading.Event()
        self.lock = threading.Lock()
        self.started = 0
        self.returned = 0

    def check(self, url: str) -> ProbeObservation:
        with self.lock:
            self.started += 1
        self.release.wait(timeout=5)
        with self.lock:
            self.returned += 1
        return ProbeObservation(status=200, latency_ms=1, error_class=None)


def test_checks_still_queued_at_the_deadline_never_start() -> None:
    probes = [_probe(i, f"probe-{i:02d}") for i in range(1, 13)]
    assert len(probes) > ops.PROBE_RUN_WORKERS
    store = _RecordingStore(*probes)
    client = _GateClient()
    try:
        ops.run_probes(_store(store), client, deadline_s=0.2)
    finally:
        client.release.set()

    # Wait until the running checks drain, then give a queued one time to start if any could.
    deadline = time.monotonic() + 5
    while client.returned < ops.PROBE_RUN_WORKERS and time.monotonic() < deadline:
        time.sleep(0.01)
    time.sleep(0.2)
    assert client.started == ops.PROBE_RUN_WORKERS
    assert [r["error_class"] for r in store.results] == [PROBE_DEADLINE_ERROR_CLASS] * 12


def test_results_carry_the_url_and_expected_status_that_were_checked() -> None:
    store = _RecordingStore(_probe(1, "atlas", url=SLOW_URL, expected_status=204))
    ops.run_probes(_store(store), _FixedClient(204))
    assert store.result_for(1)["checked"] == (SLOW_URL, 204)


def test_run_lists_enabled_probes_up_to_200_and_relists() -> None:
    store = _RecordingStore(_probe(1, "atlas"))
    probes = ops.run_probes(_store(store), _FixedClient(200))
    assert store.list_calls == [{"enabled_only": True, "limit": 200}] * 2
    assert [p.slug for p in probes] == ["atlas"]


def test_list_probes_clamps_the_limit_to_1_through_200() -> None:
    store = _RecordingStore()
    for asked in (0, 1, 200, 5000):
        ops.list_probes(_store(store), limit=asked)
    assert [c["limit"] for c in store.list_calls] == [1, 1, 200, 200]


@pytest.mark.parametrize(
    "url",
    [
        pytest.param("https://user:pw@status.atlas-service.invalid/healthz", id="credentials"),
        pytest.param("https://status.atlas-service.invalid/healthz#top", id="fragment"),
    ],
)
def test_upsert_refuses_a_bad_url_before_the_store(url: str) -> None:
    store = _RecordingStore()
    with pytest.raises(InvalidRequestError) as caught:
        ops.upsert_probe(_store(store), slug="atlas", display_name="Atlas", target_url=url)
    assert url not in str(caught.value)
    assert store.upserts == []


def test_upsert_stores_the_stripped_url() -> None:
    store = _RecordingStore()
    ops.upsert_probe(
        _store(store), slug="atlas", display_name="Atlas", target_url=f"  {STATUS_URL}\n"
    )
    assert [u["target_url"] for u in store.upserts] == [STATUS_URL]


def test_delete_of_an_unknown_slug_is_not_found() -> None:
    store = _RecordingStore(_probe(1, "atlas"))
    ops.delete_probe(_store(store), "atlas")
    with pytest.raises(NotFoundError):
        ops.delete_probe(_store(store), "never-existed")


# --- read_host_metrics -------------------------------------------------------------------------


def test_read_host_metrics_parses_a_fake_cgroup_root(tmp_path: Path) -> None:
    (tmp_path / "memory.current").write_text("1048576\n")
    (tmp_path / "memory.max").write_text("4194304\n")
    (tmp_path / "cpu.max").write_text("200000 100000\n")
    metrics = read_host_metrics(tmp_path)
    assert metrics.cgroup_memory_current_bytes == 1048576
    assert metrics.cgroup_memory_max_bytes == 4194304
    assert metrics.cgroup_cpu_quota_cores == 2.0
    assert metrics.cpu_count == os.cpu_count()


def test_read_host_metrics_unbounded_values_are_null(tmp_path: Path) -> None:
    (tmp_path / "memory.max").write_text("max\n")
    (tmp_path / "cpu.max").write_text("max 100000\n")
    metrics = read_host_metrics(tmp_path)
    assert (metrics.cgroup_memory_max_bytes, metrics.cgroup_cpu_quota_cores) == (None, None)


def test_read_host_metrics_over_an_empty_dir_is_null(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_loadavg() -> tuple[float, float, float]:
        raise OSError("load average unobtainable")

    monkeypatch.setattr(os, "getloadavg", no_loadavg)
    metrics = read_host_metrics(tmp_path)
    assert (
        metrics.load_avg_1m,
        metrics.load_avg_5m,
        metrics.load_avg_15m,
        metrics.cgroup_memory_current_bytes,
        metrics.cgroup_memory_max_bytes,
        metrics.cgroup_cpu_quota_cores,
    ) == (None, None, None, None, None, None)


def test_read_host_metrics_unreadable_file_is_null(tmp_path: Path) -> None:
    # A directory where a file should be raises IsADirectoryError, an OSError.
    (tmp_path / "memory.current").mkdir()
    (tmp_path / "cpu.max").write_bytes(b"\xff\xfe")
    metrics = read_host_metrics(tmp_path)
    assert (metrics.cgroup_memory_current_bytes, metrics.cgroup_cpu_quota_cores) == (None, None)
