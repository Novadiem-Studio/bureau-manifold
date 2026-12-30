"""The third-party gate wired from the stored project flag (run-local AC-14, campaign AC-11).

On Postgres 17: `project_third_party_policy(store)` reads `projects.allow_third_party_review`
for the spawn's run on every metered spawn. No provider here has a live transport.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from bureau.exceptions import InvalidRequestError
from bureau.models import TokenUsage
from bureau.providers.base import GuaranteedSpawnRunner, ProviderResult, SpawnSpec
from bureau.repositories.postgres import PostgresStore
from bureau.worker.runner import project_third_party_policy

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
