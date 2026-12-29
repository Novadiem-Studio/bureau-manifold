"""Operator health probes and host telemetry (R-5, R-6), shared by the REST routes.

`run_probes` fans the checks out to a small thread pool, but only the calling thread writes:
pool tasks call `client.check` and hand back an observation. At the deadline every unfinished
check is recorded as a deadline error and its late result is never read, so it never writes.
"""

from __future__ import annotations

import concurrent.futures
import time
from collections.abc import Callable

from bureau.exceptions import NotFoundError
from bureau.models import HealthProbe, HostMetrics, OpsSnapshot, ProbeOutcome, RoutingPolicySnapshot
from bureau.providers.http_probe import ProbeClient, ProbeObservation
from bureau.repositories.protocols import Store
from bureau.rules.probes import (
    PROBE_DEADLINE_ERROR_CLASS,
    classify_probe,
    probe_error_class,
    validate_probe_url,
)

MAX_PROBES = 200
PROBE_RUN_DEADLINE_SECONDS = 30.0
PROBE_RUN_WORKERS = 8
# The `last_status` column accepts 100..599 only. h11 parses any three-digit status (999), so
# an answer outside that range is recorded as an error rather than failing the column check
# and aborting the whole run.
MIN_HTTP_STATUS = 100
MAX_HTTP_STATUS = 599
PROBE_STATUS_OUT_OF_RANGE_ERROR_CLASS = "ProbeStatusOutOfRange"


def upsert_probe(
    store: Store,
    *,
    slug: str,
    display_name: str,
    target_url: str,
    expected_status: int = 200,
    enabled: bool = True,
) -> HealthProbe:
    return store.upsert_health_probe(
        slug=slug,
        display_name=display_name,
        target_url=validate_probe_url(target_url),
        expected_status=expected_status,
        enabled=enabled,
    )


def list_probes(store: Store, *, limit: int = MAX_PROBES) -> list[HealthProbe]:
    return store.list_health_probes(limit=max(1, min(limit, MAX_PROBES)))


def routing_policy(store: Store) -> RoutingPolicySnapshot:
    return store.get_routing_snapshot()


def delete_probe(store: Store, slug: str) -> None:
    if not store.delete_health_probe(slug):
        raise NotFoundError("probe not found")


def _checked(client: ProbeClient, url: str) -> ProbeObservation:
    """The pool task. A client that raises still yields an observation, so one bad probe
    cannot abort the run; only the class name travels, never the message."""
    started = time.monotonic()
    try:
        return client.check(url)
    except Exception as exc:
        elapsed = max(0, int((time.monotonic() - started) * 1000))
        return ProbeObservation(status=None, latency_ms=elapsed, error_class=type(exc).__name__)


def _result_for(
    probe: HealthProbe, obs: ProbeObservation
) -> tuple[ProbeOutcome, int | None, str | None]:
    if obs.error_class is not None:
        return "error", None, probe_error_class(obs.error_class)
    if obs.status is not None and not MIN_HTTP_STATUS <= obs.status <= MAX_HTTP_STATUS:
        return "error", None, PROBE_STATUS_OUT_OF_RANGE_ERROR_CLASS
    return classify_probe(probe.expected_status, obs.status), obs.status, None


def run_probes(
    store: Store,
    client: ProbeClient,
    *,
    deadline_s: float = PROBE_RUN_DEADLINE_SECONDS,
) -> list[HealthProbe]:
    probes = store.list_health_probes(enabled_only=True, limit=MAX_PROBES)
    # shortcut: pool threads can outlive the deadline, because the httpx2 timeout bounds each
    # phase (connect, read, ...) rather than the whole request; a whole-request bound in the
    # probe client is a follow-up. Their late results are discarded either way.
    started = time.monotonic()
    # Not a `with` block: leaving one waits for every running check, which would void the
    # deadline. Shut down without waiting instead, in `finally` so a store error cannot leak it.
    executor = concurrent.futures.ThreadPoolExecutor(
        max_workers=PROBE_RUN_WORKERS, thread_name_prefix="bureau-probe"
    )
    try:
        futures = {p.id: executor.submit(_checked, client, p.target_url) for p in probes}
        # `done` is a snapshot taken at the deadline. A check that finishes after it is in
        # `not_done` and is never read below.
        done, _not_done = concurrent.futures.wait(futures.values(), timeout=deadline_s)
        deadline_ms = max(0, int((time.monotonic() - started) * 1000))
        for probe in probes:
            future = futures[probe.id]
            if future in done:
                obs = future.result()
                outcome, status, error_class = _result_for(probe, obs)
                latency_ms = obs.latency_ms
            else:
                outcome, status, error_class = "error", None, PROBE_DEADLINE_ERROR_CLASS
                latency_ms = deadline_ms
            store.record_probe_result(
                probe.id,
                checked_url=probe.target_url,
                checked_expected_status=probe.expected_status,
                outcome=outcome,
                status=status,
                latency_ms=latency_ms,
                error_class=error_class,
            )
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
    return store.list_health_probes(enabled_only=True, limit=MAX_PROBES)


def telemetry(
    store: Store, read_host: Callable[[], HostMetrics]
) -> tuple[OpsSnapshot, HostMetrics]:
    return store.get_ops_snapshot(), read_host()
