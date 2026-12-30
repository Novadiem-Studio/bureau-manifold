"""RuntimeProvider seam, SIGTERM trap, and GuaranteedSpawnRunner (FR-9, AC-4).

Every model invocation goes through `GuaranteedSpawnRunner.execute(...)`, which:
1. Installs a real `SIGTERM` / `SIGINT` handler (when running on the main thread) so OS termination
   signals raise `SignalTerminatedError` instead of killing Python via `SIG_DFL`.
2. Records a `bureau.spawns` row (`status='started'`) before calling the provider.
3. Closes that row inside a `finally` block on every exit path (normal completion, failure,
   timeout, or `SignalTerminatedError` / `BaseException`).
"""

from __future__ import annotations

import signal
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import FrameType
from typing import Any, Literal, Protocol

from bureau.models import SpawnRecord, SpawnStatus, TokenUsage
from bureau.rules.routing import MODEL_ID_RE, SUBSCRIPTION_HOSTS, assert_host_permitted

# Given a run id, whether that run's project allows metered third-party hosts.
ThirdPartyPolicy = Callable[[int], bool]


class SignalTerminatedError(BaseException):
    """Raised when the worker receives an OS termination signal (SIGTERM / SIGINT)."""

    def __init__(self, signum: int) -> None:
        super().__init__(f"terminated by signal {signum}")
        self.signum = signum


@contextmanager
def install_termination_signals() -> Iterator[None]:
    """Convert real `SIGTERM` / `SIGINT` into `SignalTerminatedError` so `finally` blocks run."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    previous: dict[signal.Signals, Any] = {}

    def _handle_signal(signum: int, _frame: FrameType | None) -> None:
        raise SignalTerminatedError(signum)

    for sig in (signal.SIGTERM, signal.SIGINT):
        previous[sig] = signal.getsignal(sig)
        signal.signal(sig, _handle_signal)
    try:
        yield
    finally:
        for sig, prev_handler in previous.items():
            signal.signal(sig, prev_handler)


@dataclass(frozen=True)
class SpawnSpec:
    run_id: int
    role: str
    host: Literal["claude", "openai", "openrouter"]
    configured_model: str
    actual_model: str
    attempt_no: int
    prompt: str
    cwd: Path
    isolated: bool = False
    read_only: bool = False
    json_schema: str | None = None
    timeout_seconds: float = 600.0
    override_reason: str | None = None
    is_rework: bool = False
    phase: str | None = None


@dataclass(frozen=True)
class ProviderResult:
    status: Literal["complete", "failed", "timed_out", "terminated"]
    output_text: str
    usage: TokenUsage
    error_detail: str | None = None
    # The model id the provider says ran (D-12), stored over the routed alias when present.
    reported_model: str | None = None


@dataclass(frozen=True)
class CompletedSpawn:
    record: SpawnRecord
    output_text: str
    error_detail: str | None = None


class SpawnStore(Protocol):
    def start_spawn(
        self,
        *,
        run_id: int,
        role: str,
        host: str,
        configured_model: str,
        actual_model: str,
        attempt_no: int,
        override_reason: str | None = None,
        is_rework: bool = False,
        phase: str | None = None,
    ) -> SpawnRecord: ...

    def finish_spawn(
        self,
        spawn_id: int,
        *,
        status: SpawnStatus,
        usage: TokenUsage | None = None,
        actual_model: str | None = None,
    ) -> SpawnRecord: ...


class RuntimeProvider(Protocol):
    def invoke(self, spec: SpawnSpec) -> ProviderResult: ...


def _valid_model_id(reported: object) -> str | None:
    """The reported id when it fullmatches `MODEL_ID_RE`, else `None` (D-12: keep the alias).

    A blank, whitespace or NUL-bearing id would break the closing update and strand the row.
    """
    if isinstance(reported, str) and MODEL_ID_RE.fullmatch(reported) is not None:
        return reported
    return None


class GuaranteedSpawnRunner:
    """Wraps a `RuntimeProvider` so zero `started` rows can survive in `bureau.spawns`."""

    def __init__(
        self,
        store: SpawnStore,
        provider: RuntimeProvider,
        *,
        third_party_policy: ThirdPartyPolicy | None = None,
    ) -> None:
        self._store = store
        self._provider = provider
        self._third_party_policy = third_party_policy

    def execute(self, spec: SpawnSpec) -> CompletedSpawn:
        # Gate before any spawn row or provider call; an unwired runner denies metered hosts.
        # Subscription hosts never consult the policy, so they cost no extra read.
        if spec.host not in SUBSCRIPTION_HOSTS:
            policy = self._third_party_policy
            allow = policy(spec.run_id) if policy else False
            assert_host_permitted(spec.host, allow_third_party_review=allow)
        started = self._store.start_spawn(
            run_id=spec.run_id,
            role=spec.role,
            host=spec.host,
            configured_model=spec.configured_model,
            actual_model=spec.actual_model,
            attempt_no=spec.attempt_no,
            override_reason=spec.override_reason,
            is_rework=spec.is_rework,
            phase=spec.phase,
        )
        final_status: SpawnStatus = "terminated"
        final_usage: TokenUsage | None = None
        # Stays None on every exception path, so the alias written at start is kept.
        reported_model: str | None = None
        output_text = ""
        error_detail: str | None = None
        try:
            with install_termination_signals():
                result = self._provider.invoke(spec)
            final_status = result.status
            final_usage = result.usage
            reported_model = _valid_model_id(result.reported_model)
            output_text = result.output_text
            error_detail = result.error_detail
        except TimeoutError:
            final_status = "timed_out"
            raise
        except Exception:
            final_status = "failed"
            raise
        except BaseException:
            final_status = "terminated"
            raise
        finally:
            closed = self._store.finish_spawn(
                started.id,
                status=final_status,
                usage=final_usage,
                actual_model=reported_model,
            )
        return CompletedSpawn(
            record=closed,
            output_text=output_text,
            error_detail=error_detail,
        )
