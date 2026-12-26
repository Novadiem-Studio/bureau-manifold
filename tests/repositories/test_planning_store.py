"""Planning store surface: run scope paths, finding overrule, spawn phase (run-local AC-13)."""

from __future__ import annotations

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import psycopg
import pytest

from bureau.exceptions import InvalidRequestError, NotFoundError
from bureau.models import FindingInput, Run, TokenUsage, VerdictRecord
from bureau.repositories.postgres import PostgresStore

pytestmark = pytest.mark.postgres


def _run(store: PostgresStore, slug: str) -> Run:
    project = store.upsert_project(slug="atlas-service", github_repo="acme-org/atlas-service")
    return store.create_run(
        slug=slug,
        project_id=project.id,
        title="Planning store fixture",
        workflow="build-review-cold",
        enqueue=False,
    )


def _spawn_id(store: PostgresStore, run_id: int) -> int:
    return store.start_spawn(
        run_id=run_id,
        role="cold_reviewer",
        host="claude",
        configured_model="opus",
        actual_model="opus",
        attempt_no=1,
    ).id


def _finding(code: str) -> FindingInput:
    return FindingInput(
        code=code,
        severity="blocker",
        root_domain="architecture",
        anchor_path="spec.md",
        anchor_quote="## Data model",
        summary=f"Invented finding {code}",
    )


def _verdict(store: PostgresStore, run_id: int, codes: tuple[str, ...]) -> VerdictRecord:
    return store.record_verdict(
        run_id=run_id,
        spawn_id=_spawn_id(store, run_id),
        review_mode="spec_plan",
        decision="REVISE",
        findings=[_finding(c) for c in codes],
    )


def _statuses(
    store: PostgresStore, run_id: int, verdict_id: int
) -> dict[str, tuple[str, str | None]]:
    [verdict] = [v for v in store.list_verdicts(run_id) if v.id == verdict_id]
    return {f.code: (f.status, f.overrule_reason) for f in verdict.findings}


def test_scope_replace_is_a_full_replace_and_dedupes(store: PostgresStore) -> None:
    run = _run(store, "20261226-scope-replace")
    other = _run(store, "20261226-scope-other")
    store.replace_run_scope_paths(other.id, ["docs/**"])

    first = store.replace_run_scope_paths(run.id, ["src/b.py", "src/**", "src/b.py", "Docs/*.md"])
    assert first == sorted({"src/b.py", "src/**", "Docs/*.md"})
    assert store.list_run_scope_paths(run.id) == first

    second = store.replace_run_scope_paths(run.id, ["tests/**", "tests/**", "src/a_b.py"])
    assert second == ["src/a_b.py", "tests/**"]
    assert store.list_run_scope_paths(run.id) == second

    assert store.replace_run_scope_paths(run.id, []) == []
    assert store.list_run_scope_paths(run.id) == []
    assert store.list_run_scope_paths(other.id) == ["docs/**"]


def test_scope_replace_that_fails_keeps_the_old_rows(store: PostgresStore) -> None:
    run = _run(store, "20261226-scope-rollback")
    store.replace_run_scope_paths(run.id, ["src/**"])
    with pytest.raises(InvalidRequestError):
        store.replace_run_scope_paths(run.id, ["tests/**", "   "])
    assert store.list_run_scope_paths(run.id) == ["src/**"]


def test_overrule_changes_only_that_verdicts_raised_rows(store: PostgresStore) -> None:
    run = _run(store, "20261226-overrule")
    target = _verdict(store, run.id, ("arch-1", "arch-2", "arch-3"))
    sibling = _verdict(store, run.id, ("arch-1",))

    first = store.overrule_findings(target.id, {"arch-1": "out of scope for this run"})
    assert [(f.code, f.status, f.overrule_reason) for f in first] == [
        ("arch-1", "overruled", "out of scope for this run")
    ]

    # arch-1 is no longer raised: a second overrule leaves its reason and skips it in the return.
    second = store.overrule_findings(
        target.id, {"arch-1": "a later reason", "arch-2": "accepted risk"}
    )
    assert [(f.code, f.overrule_reason) for f in second] == [("arch-2", "accepted risk")]

    assert _statuses(store, run.id, target.id) == {
        "arch-1": ("overruled", "out of scope for this run"),
        "arch-2": ("overruled", "accepted risk"),
        "arch-3": ("raised", None),
    }
    assert _statuses(store, run.id, sibling.id) == {"arch-1": ("raised", None)}


def test_overrule_refuses_an_unknown_code_and_writes_nothing(store: PostgresStore) -> None:
    run = _run(store, "20261226-overrule-unknown")
    target = _verdict(store, run.id, ("arch-1",))
    # "prm-9" exists, but on another verdict: still unknown for the target.
    _verdict(store, run.id, ("prm-9",))

    with pytest.raises(InvalidRequestError):
        store.overrule_findings(target.id, {"arch-1": "accepted risk", "prm-9": "elsewhere"})
    assert _statuses(store, run.id, target.id) == {"arch-1": ("raised", None)}


@pytest.mark.parametrize("blank", ["", "   ", "\t\n"])
def test_overrule_refuses_a_blank_reason_and_writes_nothing(
    store: PostgresStore, blank: str
) -> None:
    run = _run(store, f"20261226-overrule-blank-{len(blank)}")
    target = _verdict(store, run.id, ("arch-1", "arch-2"))

    # arch-1 carries a good reason, but the whole call is refused: nothing is written for any code.
    with pytest.raises(InvalidRequestError):
        store.overrule_findings(target.id, {"arch-1": "accepted risk", "arch-2": blank})
    assert _statuses(store, run.id, target.id) == {
        "arch-1": ("raised", None),
        "arch-2": ("raised", None),
    }


def test_overrule_on_a_missing_verdict_is_not_found(store: PostgresStore) -> None:
    with pytest.raises(NotFoundError):
        store.overrule_findings(2_000_000_000, {"arch-1": "accepted risk"})


def test_scope_replace_on_a_missing_run_is_not_found(store: PostgresStore) -> None:
    with pytest.raises(NotFoundError):
        store.replace_run_scope_paths(2_000_000_000, ["src/**"])


# --- run-row lock ------------------------------------------------------------------------------


def _wait_for_lock_waiter(dsn: str, deadline_s: float = 5.0) -> None:
    end = time.monotonic() + deadline_s
    with psycopg.connect(dsn, autocommit=True) as conn:
        while time.monotonic() < end:
            # A row-lock wait shows as a transactionid lock with no database oid, so read the
            # waiting backend from pg_stat_activity instead of pg_locks.
            row = conn.execute(
                "select count(*) from pg_stat_activity"
                " where datname = current_database() and wait_event_type = 'Lock'"
            ).fetchone()
            if row is not None and int(row[0]) > 0:
                return
            time.sleep(0.05)
    raise AssertionError("the store call never blocked on the held run lock")


def _assert_waits_on_run_lock(dsn: str, run_id: int, call: Callable[[], Any]) -> Any:
    """Hold the run row elsewhere, start `call`, see it wait on the lock, release, and return."""
    with psycopg.connect(dsn) as holder:
        holder.execute("select id from bureau.runs where id = %s for no key update", (run_id,))
        with ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(call)
            try:
                _wait_for_lock_waiter(dsn)
                assert not fut.done()
            finally:
                holder.rollback()
            return fut.result(timeout=10)


def test_scope_replace_waits_on_the_run_row_lock(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    run = _run(store, "20261226-scope-lock")
    result = _assert_waits_on_run_lock(
        migrated_db_urls["service"],
        run.id,
        lambda: store.replace_run_scope_paths(run.id, ["src/**"]),
    )
    assert result == ["src/**"]
    assert store.list_run_scope_paths(run.id) == ["src/**"]


def test_overrule_waits_on_the_run_row_lock(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    run = _run(store, "20261226-overrule-lock")
    target = _verdict(store, run.id, ("arch-1",))
    result = _assert_waits_on_run_lock(
        migrated_db_urls["service"],
        run.id,
        lambda: store.overrule_findings(target.id, {"arch-1": "accepted risk"}),
    )
    assert [(f.code, f.status) for f in result] == [("arch-1", "overruled")]


def test_start_spawn_phase_round_trips_through_every_read(store: PostgresStore) -> None:
    run = _run(store, "20261226-spawn-phase")
    started = store.start_spawn(
        run_id=run.id,
        role="architect",
        host="claude",
        configured_model="opus",
        actual_model="opus",
        attempt_no=1,
        phase="spec_plan",
    )
    assert started.phase == "spec_plan"

    finished = store.finish_spawn(started.id, status="complete", usage=TokenUsage(turns=1))
    assert (finished.status, finished.phase) == ("complete", "spec_plan")
    # A second finish takes the read-back path of an already closed spawn.
    again = store.finish_spawn(started.id, status="failed")
    assert (again.status, again.phase) == ("complete", "spec_plan")

    [listed] = store.list_spawns(run.id)
    assert listed.phase == "spec_plan"


def test_spawn_without_a_phase_reads_back_none(store: PostgresStore) -> None:
    run = _run(store, "20261226-spawn-no-phase")
    started = store.start_spawn(
        run_id=run.id,
        role="mage",
        host="claude",
        configured_model="sonnet",
        actual_model="sonnet",
        attempt_no=1,
    )
    assert started.phase is None
    assert store.finish_spawn(started.id, status="complete").phase is None
    [listed] = store.list_spawns(run.id)
    assert listed.phase is None
