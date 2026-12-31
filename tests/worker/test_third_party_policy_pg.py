"""The third-party gate wired from the stored project flag (run-local AC-14, campaign AC-11).

On Postgres 17: `project_third_party_policy(store)` reads `projects.allow_third_party_review`
for the spawn's run on every metered spawn. No provider here has a live transport.
"""

from __future__ import annotations

import socket
import subprocess
from pathlib import Path
from typing import NoReturn, cast

import pytest

from bureau.exceptions import InvalidRequestError
from bureau.models import TokenUsage
from bureau.providers.base import (
    GuaranteedSpawnRunner,
    ProviderResult,
    RuntimeProvider,
    SpawnSpec,
)
from bureau.repositories.postgres import PostgresStore
from bureau.worker.git_ops import GitWorktreeManager
from bureau.worker.github_delivery import DeliveryTransport
from bureau.worker.runner import StepWorker, project_third_party_policy

pytestmark = pytest.mark.postgres

REPO = "acme-org/atlas-service"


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


def _spec(run_id: int, tmp_path: Path) -> SpawnSpec:
    return SpawnSpec(
        run_id=run_id,
        role="cold_reviewer",
        host="openrouter",
        configured_model="model-alpha-7",
        actual_model="model-alpha-7",
        attempt_no=1,
        prompt="Review the diff",
        cwd=tmp_path,
    )


def _seed_run(store: PostgresStore, *, allow: bool) -> int:
    project = store.upsert_project(
        slug="atlas-service", github_repo=REPO, allow_third_party_review=allow
    )
    run = store.create_run(
        slug="20261229-third-party-gate",
        project_id=project.id,
        title="Third-party gate",
        workflow="build-review-cold",
    )
    return run.id


def test_stored_flag_false_refuses_and_writes_no_spawn(
    store: PostgresStore, tmp_path: Path
) -> None:
    run_id = _seed_run(store, allow=False)
    runner = GuaranteedSpawnRunner(
        store, _UntouchableProvider(), third_party_policy=project_third_party_policy(store)
    )

    with pytest.raises(InvalidRequestError, match="requires allow_third_party_review"):
        runner.execute(_spec(run_id, tmp_path))

    assert store.list_spawns(run_id) == []


def test_flag_flipped_true_reaches_provider_and_writes_one_closed_spawn(
    store: PostgresStore, tmp_path: Path
) -> None:
    run_id = _seed_run(store, allow=False)
    provider = _CountingProvider()
    runner = GuaranteedSpawnRunner(
        store, provider, third_party_policy=project_third_party_policy(store)
    )
    with pytest.raises(InvalidRequestError):
        runner.execute(_spec(run_id, tmp_path))
    assert provider.calls == 0

    # The same runner sees the flip: the flag is read per spawn, never cached.
    store.upsert_project(slug="atlas-service", github_repo=REPO, allow_third_party_review=True)
    done = runner.execute(_spec(run_id, tmp_path))

    assert provider.calls == 1
    spawns = store.list_spawns(run_id)
    assert [(s.status, s.host) for s in spawns] == [("complete", "openrouter")]
    assert spawns[0].ended_at is not None
    assert done.record.id == spawns[0].id


def test_unknown_run_id_denies(store: PostgresStore, tmp_path: Path) -> None:
    _seed_run(store, allow=True)
    policy = project_third_party_policy(store)
    runner = GuaranteedSpawnRunner(store, _UntouchableProvider(), third_party_policy=policy)

    assert policy(987_654) is False
    with pytest.raises(InvalidRequestError, match="requires allow_third_party_review"):
        runner.execute(_spec(987_654, tmp_path))


# StepWorker wiring: the worker's own runner, exactly as `StepWorker.__init__` builds it, must
# carry the stored-flag policy. A runner built by hand (above) cannot catch a worker that drops
# or replaces the policy.


@pytest.fixture
def network_tripwires(monkeypatch: pytest.MonkeyPatch) -> None:
    # psycopg talks to Postgres through libpq, not `socket.socket`, so the store keeps working.
    def _no_connect(*args: object, **kwargs: object) -> NoReturn:
        pytest.fail("socket connect attempted")

    def _no_popen(*args: object, **kwargs: object) -> NoReturn:
        pytest.fail("subprocess spawned")

    monkeypatch.setattr(socket.socket, "connect", _no_connect)
    monkeypatch.setattr(subprocess, "Popen", _no_popen)


def _step_worker(store: PostgresStore, provider: RuntimeProvider, tmp_path: Path) -> StepWorker:
    # Safe cast: a spawn through the worker's runner never reaches delivery; any use of the
    # placeholder fails loudly with AttributeError.
    return StepWorker(
        worker_id="worker-third-party",
        store=store,
        provider=provider,
        git_manager=GitWorktreeManager(
            mirrors_root=tmp_path / "mirrors", worktrees_root=tmp_path / "wt"
        ),
        delivery=cast(DeliveryTransport, object()),
        lease_seconds=0,
    )


def test_step_worker_runner_refuses_when_stored_flag_false(
    store: PostgresStore, tmp_path: Path, network_tripwires: None
) -> None:
    run_id = _seed_run(store, allow=False)
    worker = _step_worker(store, _UntouchableProvider(), tmp_path)

    with pytest.raises(
        InvalidRequestError, match="^third-party host requires allow_third_party_review$"
    ):
        worker._spawn_runner.execute(_spec(run_id, tmp_path))

    assert store.list_spawns(run_id) == []


def test_step_worker_runner_reaches_provider_when_stored_flag_true(
    store: PostgresStore, tmp_path: Path, network_tripwires: None
) -> None:
    run_id = _seed_run(store, allow=True)
    provider = _CountingProvider()
    worker = _step_worker(store, provider, tmp_path)

    done = worker._spawn_runner.execute(_spec(run_id, tmp_path))

    assert provider.calls == 1
    spawns = store.list_spawns(run_id)
    assert [(s.status, s.host) for s in spawns] == [("complete", "openrouter")]
    assert spawns[0].ended_at is not None
    assert done.record.id == spawns[0].id
