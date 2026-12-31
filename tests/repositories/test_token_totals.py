"""`Store.get_run_token_totals` and `conductor_share` (run-local AC-15, campaign AC-11).

Spawn rows are seeded through the store's own `start_spawn` / `finish_spawn`; no provider runs.
"""

from __future__ import annotations

import pytest

from bureau.models import RunTokenTotals, SpawnRecord, SpawnStatus, TokenUsage
from bureau.repositories.postgres import PostgresStore
from bureau.rules.accounting import (
    CONDUCTOR_ROLE,
    CONDUCTOR_SHARE_LIMIT,
    CONDUCTOR_SHARE_TARGET,
    conductor_share,
)


def _tokens(s: SpawnRecord) -> int:
    return sum(
        v or 0
        for v in (
            s.input_tokens,
            s.cache_create_tokens,
            s.cache_read_tokens,
            s.output_tokens,
            s.advisor_tokens,
        )
    )


def _python_totals(spawns: list[SpawnRecord]) -> RunTokenTotals:
    return RunTokenTotals(
        conductor_tokens=sum(_tokens(s) for s in spawns if s.role == CONDUCTOR_ROLE),
        total_tokens=sum(_tokens(s) for s in spawns),
    )


def _run(store: PostgresStore, slug: str) -> int:
    project = store.upsert_project(slug="atlas-service", github_repo="acme-org/atlas-service")
    run = store.create_run(
        slug=slug,
        project_id=project.id,
        title="Count the run's tokens",
        workflow="execute-plan",
        enqueue=False,
    )
    return run.id


def _spawn(
    store: PostgresStore,
    run_id: int,
    role: str,
    *,
    status: SpawnStatus | None = "complete",
    usage: TokenUsage | None = None,
) -> None:
    """One spawn row; `status=None` leaves it `started`, so every token column stays null."""
    spawn = store.start_spawn(
        run_id=run_id,
        role=role,
        host="claude",
        configured_model="model-alpha-7",
        actual_model="model-alpha-7",
        attempt_no=1,
    )
    if status is not None:
        store.finish_spawn(spawn.id, status=status, usage=usage)


def _usage(base: int) -> TokenUsage:
    """Distinct per-column values, so dropping any one column changes the sum."""
    return TokenUsage(
        turns=1,
        input_tokens=base,
        cache_create_tokens=base * 10,
        cache_read_tokens=base * 100,
        output_tokens=base * 1_000,
        advisor_tokens=base * 10_000,
    )


pg = pytest.mark.postgres


@pg
def test_totals_match_python_sum(store: PostgresStore) -> None:
    run_id = _run(store, "20261229-tokens-sum")
    _spawn(store, run_id, CONDUCTOR_ROLE, usage=_usage(1))
    _spawn(store, run_id, CONDUCTOR_ROLE, status="failed", usage=_usage(2))
    _spawn(store, run_id, "architect", usage=_usage(3))
    _spawn(store, run_id, "cold_reviewer", status="timed_out", usage=_usage(4))
    _spawn(store, run_id, "spellwright", usage=_usage(5))

    totals = store.get_run_token_totals(run_id)

    assert totals == _python_totals(store.list_spawns(run_id))
    # Conductor rows counted in both numbers: 1+2 and 1+..+5, times 11,111 for the five columns.
    assert totals == RunTokenTotals(conductor_tokens=3 * 11_111, total_tokens=15 * 11_111)


@pg
def test_null_token_columns_count_as_zero(store: PostgresStore) -> None:
    run_id = _run(store, "20261229-tokens-nulls")
    _spawn(store, run_id, CONDUCTOR_ROLE, status=None)
    _spawn(store, run_id, "architect", status="terminated", usage=None)
    _spawn(store, run_id, "architect", usage=_usage(2))

    spawns = store.list_spawns(run_id)
    assert sum(1 for s in spawns if s.input_tokens is None) == 2
    assert store.get_run_token_totals(run_id) == RunTokenTotals(
        conductor_tokens=0, total_tokens=2 * 11_111
    )
    assert store.get_run_token_totals(run_id) == _python_totals(spawns)


@pg
def test_only_spawn_rows_where_all_columns_are_null_give_zero(store: PostgresStore) -> None:
    run_id = _run(store, "20261229-tokens-all-null")
    _spawn(store, run_id, CONDUCTOR_ROLE, status=None)
    _spawn(store, run_id, "architect", status="failed", usage=None)

    assert store.get_run_token_totals(run_id) == RunTokenTotals(0, 0)


@pg
def test_totals_count_only_the_named_run(store: PostgresStore) -> None:
    first = _run(store, "20261229-tokens-first")
    second = _run(store, "20261229-tokens-second")
    _spawn(store, first, CONDUCTOR_ROLE, usage=_usage(1))
    _spawn(store, first, "architect", usage=_usage(2))
    _spawn(store, second, CONDUCTOR_ROLE, usage=_usage(7))
    _spawn(store, second, "spellwright", usage=_usage(9))

    assert store.get_run_token_totals(first) == RunTokenTotals(1 * 11_111, 3 * 11_111)
    assert store.get_run_token_totals(second) == RunTokenTotals(7 * 11_111, 16 * 11_111)
    for run_id in (first, second):
        assert store.get_run_token_totals(run_id) == _python_totals(store.list_spawns(run_id))


@pg
def test_run_with_no_spawns_gives_zero_zero(store: PostgresStore) -> None:
    run_id = _run(store, "20261229-tokens-empty")
    assert store.get_run_token_totals(run_id) == RunTokenTotals(0, 0)
    assert store.get_run_token_totals(run_id + 10_000) == RunTokenTotals(0, 0)


def test_conductor_share_is_none_for_a_zero_total() -> None:
    assert conductor_share(RunTokenTotals(0, 0)) is None


@pytest.mark.parametrize(
    ("conductor", "total", "expected"),
    [(0, 10, 0.0), (1, 4, 0.25), (4_800, 280_800, 4_800 / 280_800), (7, 7, 1.0)],
)
def test_conductor_share_is_the_exact_ratio(conductor: int, total: int, expected: float) -> None:
    assert conductor_share(RunTokenTotals(conductor, total)) == expected


def test_share_thresholds() -> None:
    assert (CONDUCTOR_SHARE_LIMIT, CONDUCTOR_SHARE_TARGET) == (0.10, 0.05)
