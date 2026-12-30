"""The third-party host gate in `GuaranteedSpawnRunner.execute` (run-local AC-13, campaign AC-11).

A metered host is refused before any spawn row is written, any provider is invoked or any
network-capable call is made. Every fake here fails the test if it is touched where no spawn is
expected; no provider module with a live transport is imported.
"""

from __future__ import annotations

import socket
import subprocess
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, NoReturn

import pytest

from bureau.exceptions import InvalidRequestError
from bureau.models import SpawnRecord, SpawnStatus, TokenUsage
from bureau.providers.base import GuaranteedSpawnRunner, ProviderResult, SpawnSpec

NOW = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)


class _RecordingStore:
    """Counts `start_spawn` calls and keeps every row in memory."""

    def __init__(self) -> None:
        self.start_calls = 0
        self.spawns: dict[int, SpawnRecord] = {}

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
    ) -> SpawnRecord:
        self.start_calls += 1
        rec = SpawnRecord(
            id=len(self.spawns) + 1,
            run_id=run_id,
            role=role,
            host=host,
            configured_model=configured_model,
            actual_model=actual_model,
            override_reason=override_reason,
            attempt_no=attempt_no,
            is_rework=is_rework,
            status="started",
            turns=None,
            input_tokens=None,
            cache_create_tokens=None,
            cache_read_tokens=None,
            output_tokens=None,
            advisor_tokens=None,
            started_at=NOW,
            ended_at=None,
            phase=phase,
        )
        self.spawns[rec.id] = rec
        return rec

    def finish_spawn(
        self,
        spawn_id: int,
        *,
        status: SpawnStatus,
        usage: TokenUsage | None = None,
        actual_model: str | None = None,
    ) -> SpawnRecord:
        _ = actual_model
        used = usage or TokenUsage()
        rec = replace(
            self.spawns[spawn_id],
            status=status,
            turns=used.turns,
            input_tokens=used.input_tokens,
            output_tokens=used.output_tokens,
            ended_at=NOW,
        )
        self.spawns[spawn_id] = rec
        return rec


class _UntouchableProvider:
    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        _ = spec
        pytest.fail("provider invoked for a refused host")


class _CountingProvider:
    def __init__(self) -> None:
        self.calls = 0

    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        _ = spec
        self.calls += 1
        return ProviderResult(
            status="complete",
            output_text="done",
            usage=TokenUsage(turns=1, input_tokens=120, output_tokens=40),
        )


class _CountingPolicy:
    def __init__(self, answer: bool) -> None:
        self.answer = answer
        self.calls: list[int] = []

    def __call__(self, run_id: int) -> bool:
        self.calls.append(run_id)
        return self.answer


def _untouchable_policy(run_id: int) -> bool:
    pytest.fail(f"policy consulted for a subscription host (run {run_id})")


@pytest.fixture(autouse=True)
def _network_tripwires(monkeypatch: pytest.MonkeyPatch) -> None:
    def _no_connect(*args: object, **kwargs: object) -> NoReturn:
        pytest.fail("socket connect attempted")

    def _no_popen(*args: object, **kwargs: object) -> NoReturn:
        pytest.fail("subprocess spawned")

    monkeypatch.setattr(socket.socket, "connect", _no_connect)
    monkeypatch.setattr(subprocess, "Popen", _no_popen)


def _spec(host: Literal["claude", "openai", "openrouter"], tmp_path: Path) -> SpawnSpec:
    return SpawnSpec(
        run_id=41,
        role="cold_reviewer",
        host=host,
        configured_model="model-alpha-7",
        actual_model="model-alpha-7",
        attempt_no=1,
        prompt="Review the diff",
        cwd=tmp_path,
    )


def test_openrouter_refused_before_any_spawn_or_network(tmp_path: Path) -> None:
    store = _RecordingStore()
    policy = _CountingPolicy(answer=False)
    runner = GuaranteedSpawnRunner(store, _UntouchableProvider(), third_party_policy=policy)

    with pytest.raises(
        InvalidRequestError, match="^third-party host requires allow_third_party_review$"
    ):
        runner.execute(_spec("openrouter", tmp_path))

    assert store.start_calls == 0
    assert store.spawns == {}
    assert policy.calls == [41]


def test_unwired_runner_denies(tmp_path: Path) -> None:
    store = _RecordingStore()
    runner = GuaranteedSpawnRunner(store, _UntouchableProvider())

    with pytest.raises(InvalidRequestError, match="requires allow_third_party_review"):
        runner.execute(_spec("openrouter", tmp_path))

    assert store.start_calls == 0


def test_allowed_policy_reaches_provider_and_closes_spawn(tmp_path: Path) -> None:
    store = _RecordingStore()
    provider = _CountingProvider()
    policy = _CountingPolicy(answer=True)
    runner = GuaranteedSpawnRunner(store, provider, third_party_policy=policy)

    done = runner.execute(_spec("openrouter", tmp_path))

    assert provider.calls == 1
    assert policy.calls == [41]
    assert store.start_calls == 1
    assert done.record.status == "complete"
    assert done.record.ended_at is not None
    assert [r.status for r in store.spawns.values()] == ["complete"]


def test_claude_never_consults_policy(tmp_path: Path) -> None:
    store = _RecordingStore()
    provider = _CountingProvider()
    runner = GuaranteedSpawnRunner(store, provider, third_party_policy=_untouchable_policy)

    done = runner.execute(_spec("claude", tmp_path))

    assert provider.calls == 1
    assert store.start_calls == 1
    assert done.record.status == "complete"


def test_openai_never_consults_policy(tmp_path: Path) -> None:
    store = _RecordingStore()
    provider = _CountingProvider()
    runner = GuaranteedSpawnRunner(store, provider, third_party_policy=_untouchable_policy)

    done = runner.execute(_spec("openai", tmp_path))

    assert provider.calls == 1
    assert store.start_calls == 1
    assert done.record.status == "complete"
