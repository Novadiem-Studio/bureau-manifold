"""`spawns.actual_model` records the model the provider reports (AC-17, issue #35; Postgres 17).

Every spawn goes through `GuaranteedSpawnRunner` wrapping a stub provider; no live provider.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from bureau.models import SpawnRecord, TokenUsage
from bureau.providers.base import GuaranteedSpawnRunner, ProviderResult, SpawnSpec
from bureau.repositories.postgres import PostgresStore

pytestmark = pytest.mark.postgres

ALIAS = "opus"
REPORTED = "model-alpha-7"


class _StubProvider:
    def __init__(self, result: ProviderResult) -> None:
        self._result = result
        self.calls = 0

    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        _ = spec
        self.calls += 1
        return self._result


def _spec(store: PostgresStore, tmp_path: Path, slug: str) -> SpawnSpec:
    project = store.upsert_project(slug="atlas-service", github_repo="acme-org/atlas-service")
    run = store.create_run(
        slug=slug,
        project_id=project.id,
        title="Record the reported model",
        workflow="build-review-cold",
        enqueue=False,
    )
    return SpawnSpec(
        run_id=run.id,
        role="systemsmith",
        host="claude",
        configured_model=ALIAS,
        actual_model=ALIAS,
        attempt_no=1,
        prompt="Build step",
        cwd=tmp_path,
    )


def _only_spawn(store: PostgresStore, run_id: int) -> SpawnRecord:
    spawns = store.list_spawns(run_id)
    assert len(spawns) == 1
    return spawns[0]


def test_reported_model_replaces_the_alias(store: PostgresStore, tmp_path: Path) -> None:
    spec = _spec(store, tmp_path, "20261229-model-reported")
    provider = _StubProvider(
        ProviderResult(
            status="complete",
            output_text="done",
            usage=TokenUsage(turns=2, input_tokens=10, output_tokens=5),
            reported_model=REPORTED,
        )
    )

    done = GuaranteedSpawnRunner(store, provider).execute(spec)

    assert provider.calls == 1
    assert done.record.actual_model == REPORTED
    stored = _only_spawn(store, spec.run_id)
    assert stored.status == "complete"
    assert stored.actual_model == REPORTED
    assert stored.configured_model == ALIAS
    assert (stored.turns, stored.input_tokens, stored.output_tokens) == (2, 10, 5)


def test_no_reported_model_keeps_the_alias(store: PostgresStore, tmp_path: Path) -> None:
    spec = _spec(store, tmp_path, "20261229-model-none")
    provider = _StubProvider(
        ProviderResult(status="complete", output_text="done", usage=TokenUsage())
    )

    GuaranteedSpawnRunner(store, provider).execute(spec)

    stored = _only_spawn(store, spec.run_id)
    assert stored.status == "complete"
    assert stored.actual_model == ALIAS
    assert stored.configured_model == ALIAS


def test_failed_spawn_records_the_reported_model(store: PostgresStore, tmp_path: Path) -> None:
    spec = _spec(store, tmp_path, "20261229-model-failed")
    provider = _StubProvider(
        ProviderResult(
            status="failed",
            output_text="boom",
            usage=TokenUsage(turns=1),
            error_detail="exit 1",
            reported_model=REPORTED,
        )
    )

    done = GuaranteedSpawnRunner(store, provider).execute(spec)

    assert done.error_detail == "exit 1"
    stored = _only_spawn(store, spec.run_id)
    assert stored.status == "failed"
    assert stored.actual_model == REPORTED
    assert stored.configured_model == ALIAS


@pytest.mark.parametrize(
    ("bad_id", "slug"),
    [
        ("", "20261229-model-empty"),
        ("   ", "20261229-model-blank"),
        ("a\x00b", "20261229-model-nul"),
    ],
    ids=["empty", "whitespace", "nul"],
)
def test_invalid_reported_model_keeps_the_alias_and_closes_the_row(
    store: PostgresStore, tmp_path: Path, bad_id: str, slug: str
) -> None:
    spec = _spec(store, tmp_path, slug)
    provider = _StubProvider(
        ProviderResult(
            status="complete",
            output_text="done",
            usage=TokenUsage(turns=3, input_tokens=12, output_tokens=7),
            reported_model=bad_id,
        )
    )

    done = GuaranteedSpawnRunner(store, provider).execute(spec)

    assert done.output_text == "done"
    assert done.record.actual_model == ALIAS
    stored = _only_spawn(store, spec.run_id)
    assert stored.status == "complete"
    assert stored.actual_model == ALIAS
    assert stored.configured_model == ALIAS
    assert (stored.turns, stored.input_tokens, stored.output_tokens) == (3, 12, 7)


def test_provider_exception_keeps_the_alias(store: PostgresStore, tmp_path: Path) -> None:
    spec = _spec(store, tmp_path, "20261229-model-raised")

    class _RaisingProvider:
        def invoke(self, spec: SpawnSpec) -> ProviderResult:
            _ = spec
            raise RuntimeError("provider blew up")

    with pytest.raises(RuntimeError):
        GuaranteedSpawnRunner(store, _RaisingProvider()).execute(spec)

    stored = _only_spawn(store, spec.run_id)
    assert stored.status == "failed"
    assert stored.actual_model == ALIAS


def test_closing_an_already_closed_spawn_leaves_it_alone(store: PostgresStore) -> None:
    project = store.upsert_project(slug="atlas-service", github_repo="acme-org/atlas-service")
    run = store.create_run(
        slug="20261229-model-closed",
        project_id=project.id,
        title="Record the reported model",
        workflow="build-review-cold",
        enqueue=False,
    )
    started = store.start_spawn(
        run_id=run.id,
        role="systemsmith",
        host="claude",
        configured_model=ALIAS,
        actual_model=ALIAS,
        attempt_no=1,
    )
    first = store.finish_spawn(started.id, status="complete", actual_model=REPORTED)
    again = store.finish_spawn(started.id, status="failed", actual_model="model-beta-2")

    assert first.actual_model == REPORTED
    assert (again.status, again.actual_model) == ("complete", REPORTED)
