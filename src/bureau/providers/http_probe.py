"""Operator health probe HTTP client (R-5).

One GET per check: redirects are not followed, proxy env vars are ignored, and the response is
closed as soon as its headers arrive, so a target's body is never read or stored. Every failure
comes back as an observation carrying the exception's class name, never its message (which can
hold the URL or the remote's text).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Protocol

import httpx2

DEFAULT_TIMEOUT_SECONDS = 5.0
USER_AGENT = "bureau-manifold-probe"


@dataclass(frozen=True)
class ProbeObservation:
    status: int | None
    latency_ms: int
    error_class: str | None


class ProbeClient(Protocol):
    def check(self, url: str) -> ProbeObservation: ...


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.monotonic() - started) * 1000))


# shortcut: one httpx2 client per check (no pooling across probes); share one per run if
# 200-probe runs show the per-client setup cost.
class HttpProbeClient:
    def __init__(
        self,
        *,
        timeout_s: float = DEFAULT_TIMEOUT_SECONDS,
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        self._timeout_s = timeout_s
        self._transport = transport

    def check(self, url: str) -> ProbeObservation:
        started = time.monotonic()
        # Catch `Exception`: a timeout, a refused connection, a TLS failure and a malformed URL
        # are all a probe result, never a failed run.
        try:
            with (
                httpx2.Client(
                    timeout=self._timeout_s,
                    follow_redirects=False,
                    trust_env=False,
                    transport=self._transport,
                    headers={"user-agent": USER_AGENT},
                ) as client,
                client.stream("GET", url) as response,
            ):
                status = response.status_code
        except Exception as exc:
            return ProbeObservation(
                status=None, latency_ms=_elapsed_ms(started), error_class=type(exc).__name__
            )
        return ProbeObservation(status=status, latency_ms=_elapsed_ms(started), error_class=None)
