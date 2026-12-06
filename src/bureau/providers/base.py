"""RuntimeProvider seam and GuaranteedSpawnRunner (FR-9, AC-4).

Every model invocation goes through `GuaranteedSpawnRunner.execute(...)`, which records a
`bureau.spawns` row (`status='started'`) before calling the provider and closes that row inside a
`finally` block on every exit path (normal completion, failure, timeout, or `BaseException` /
signal interruption).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from bureau.models import SpawnRecord, SpawnStatus, TokenUsage
from bureau.repositories.protocols import Store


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
    timeout_seconds: float = 600.0
    override_reason: str | None = None
    is_rework: bool = False


@dataclass(frozen=True)
class ProviderResult:
    status: Literal["complete", "failed", "timed_out", "terminated"]
    output_text: str
    usage: TokenUsage
    error_detail: str | None = None


@dataclass(frozen=True)
class CompletedSpawn:
    record: SpawnRecord
    output_text: str
    error_detail: str | None = None


class RuntimeProvider(Protocol):
    def invoke(self, spec: SpawnSpec) -> ProviderResult: ...


class GuaranteedSpawnRunner:
    """Wraps a `RuntimeProvider` so zero `started` rows can survive in `bureau.spawns`."""

    def __init__(self, store: Store, provider: RuntimeProvider) -> None:
        self._store = store
        self._provider = provider

    def execute(self, spec: SpawnSpec) -> CompletedSpawn:
        started = self._store.start_spawn(
            run_id=spec.run_id,
            role=spec.role,
            host=spec.host,
            configured_model=spec.configured_model,
            actual_model=spec.actual_model,
            attempt_no=spec.attempt_no,
            override_reason=spec.override_reason,
            is_rework=spec.is_rework,
        )
        final_status: SpawnStatus = "terminated"
        final_usage: TokenUsage | None = None
        output_text = ""
        error_detail: str | None = None
        try:
            result = self._provider.invoke(spec)
            final_status = result.status
            final_usage = result.usage
            output_text = result.output_text
            error_detail = result.error_detail
        except TimeoutError:
            final_status = "timed_out"
            raise
        except Exception:
            final_status = "failed"
            raise
        except BaseException:
            # KeyboardInterrupt, SystemExit, or SIGTERM handler raising BaseException
            final_status = "terminated"
            raise
        finally:
            closed = self._store.finish_spawn(
                started.id,
                status=final_status,
                usage=final_usage,
            )
        return CompletedSpawn(
            record=closed,
            output_text=output_text,
            error_detail=error_detail,
        )
