"""Interview store contract (FR-11; run spec D-4, D-5, D-9, D-10, D-12, D-13; AC-3..AC-6).

Pins zero-enqueue-until-approve, the in-transaction phase guards, and the run-then-checkpoint
lock order shared by `decide_checkpoint` and `cancel_intake_run`.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from bureau.exceptions import WrongPhaseError
from bureau.models import Checkpoint, CheckpointOption, Project, Run
from bureau.repositories.postgres import PostgresStore
from bureau.rules.interview import (
    GRILL_OPTIONS,
    INTAKE_PHASES,
    INTERVIEW_PHASE,
    RATIFICATION_PHASE,
    SPEC_ARTIFACT_NAME,
    SPEC_SLOTS,
    grill_question,
)

pytestmark = pytest.mark.postgres

GRILL = tuple(CheckpointOption(o, k, label) for o, k, label in GRILL_OPTIONS)
SPEC_TEXT = "# Spec: Usage export\n\n## Outcome\n\nReports.\n"


def _project(store: PostgresStore) -> Project:
    return store.upsert_project(slug="atlas-service", github_repo="acme-org/atlas-service")


def _active_jobs(dsn: str, run_id: int) -> int:
    with psycopg.connect(dsn) as conn:
        row = conn.execute(
            "select count(*) from bureau.worker_jobs"
            " where run_id = %s and status in ('pending', 'leased')",
            (run_id,),
        ).fetchone()
    assert row is not None
    return int(row[0])


def _interview_run(store: PostgresStore, slug: str) -> Run:
    project = _project(store)
    return store.create_interview_run(
        slug=slug,
        project_id=project.id,
        title="Usage export",
        workflow="build-review-cold",
        initial_prompt="Export nightly usage reports.",
    )


def _ratification_run(store: PostgresStore, slug: str) -> tuple[Run, Checkpoint]:
    run = _interview_run(store, slug)
    store.upsert_run_decisions(
        run.id,
        decisions={slot: f"{slot} answer" for slot in SPEC_SLOTS},
        turn_text="Q: everything\n\nA: all slots",
        source="mcp",
        actor="operator",
        require_run_phase=INTERVIEW_PHASE,
    )
    _, cp = store.open_ratification_checkpoint(
        run.id,
        artifact_kind="spec",
        artifact_name=SPEC_ARTIFACT_NAME,
        content_text=SPEC_TEXT,
        checkpoint_kind="grill",
        question=grill_question(1),
        options=GRILL,
        require_run_phase=INTERVIEW_PHASE,
        set_run_phase=RATIFICATION_PHASE,
    )
    return run, cp


def _approve(store: PostgresStore, cp_id: int) -> tuple[Checkpoint, bool]:
    return store.decide_checkpoint(
        cp_id,
        decision_text="approve",
        source="mcp",
        enqueue=True,
        require_run_phase=RATIFICATION_PHASE,
        set_run_status="queued",
        set_run_phase="queued",
    )


def _kinds(store: PostgresStore, run_id: int) -> list[str]:
    return [c.kind for c in store.list_commands(run_id)]


# --- create ------------------------------------------------------------------------------------


def test_interview_run_enqueues_nothing_while_direct_run_enqueues_one(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    dsn = migrated_db_urls["service"]
    run = _interview_run(store, "20261207-intake")
    assert (run.status, run.phase) == ("awaiting_human", "interview")
    assert _active_jobs(dsn, run.id) == 0
    commands = store.list_commands(run.id)
    assert [(c.kind, c.body_text) for c in commands] == [
        ("dispatch", "Export nightly usage reports.")
    ]

    # S-1: the direct path is unchanged, queued/queued with exactly one pending job.
    direct = store.create_run(
        slug="20261207-direct",
        project_id=run.project_id,
        title="Direct build",
        workflow="build-review-cold",
    )
    assert (direct.status, direct.phase) == ("queued", "queued")
    assert _active_jobs(dsn, direct.id) == 1
    assert _kinds(store, direct.id) == ["dispatch"]


# --- decisions ---------------------------------------------------------------------------------


def test_upsert_run_decisions_overwrites_and_records_each_turn(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    run = _interview_run(store, "20261207-answers")
    first = store.upsert_run_decisions(
        run.id,
        decisions={"outcome": "v1 outcome", "scope": "v1 scope"},
        turn_text="Q: what and where?",
        source="mcp",
        actor="operator",
        require_run_phase=INTERVIEW_PHASE,
    )
    assert [(d.decision_key, d.decision_value) for d in first] == [
        ("outcome", "v1 outcome"),
        ("scope", "v1 scope"),
    ]
    second = store.upsert_run_decisions(
        run.id,
        decisions={"outcome": "v2 outcome"},
        turn_text="Q: revise outcome",
        source="web",
        actor="operator",
        require_run_phase=INTERVIEW_PHASE,
    )
    assert [(d.decision_key, d.decision_value) for d in second] == [
        ("outcome", "v2 outcome"),
        ("scope", "v1 scope"),
    ]
    assert second[0].id == first[0].id
    assert second[0].created_at == first[0].created_at
    assert store.list_run_decisions(run.id) == second

    commands = store.list_commands(run.id)
    assert [c.kind for c in commands] == ["dispatch", "interview_turn", "interview_turn"]
    assert commands[2].body_text == "Q: revise outcome"
    assert _active_jobs(migrated_db_urls["service"], run.id) == 0


def test_upsert_run_decisions_wrong_phase_writes_nothing(store: PostgresStore) -> None:
    run = _interview_run(store, "20261207-wrong-phase")
    store.update_run_state(run.id, phase=RATIFICATION_PHASE)
    with pytest.raises(WrongPhaseError):
        store.upsert_run_decisions(
            run.id,
            decisions={"outcome": "late"},
            turn_text="Q: late",
            source="mcp",
            actor="operator",
            require_run_phase=INTERVIEW_PHASE,
        )
    assert store.list_run_decisions(run.id) == []
    assert _kinds(store, run.id) == ["dispatch"]


# --- ratification ------------------------------------------------------------------------------


def test_open_ratification_checkpoint_is_atomic_and_phase_guarded(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    run, cp = _ratification_run(store, "20261207-finish")
    artifacts = store.list_artifacts(run.id)
    assert [(a.kind, a.name, a.version_no) for a in artifacts] == [("spec", "spec.md", 1)]
    assert artifacts[0].content_text == SPEC_TEXT
    assert cp.kind == "grill" and cp.status == "open"
    assert cp.artifact_version_id == artifacts[0].id
    assert [(o.ordinal, o.option_key) for o in cp.options] == [(1, "approve"), (2, "revise")]
    assert cp.question == grill_question(1)
    current = store.get_run_by_id(run.id)
    assert current is not None
    assert (current.status, current.phase) == ("awaiting_human", RATIFICATION_PHASE)
    assert _active_jobs(migrated_db_urls["service"], run.id) == 0

    with pytest.raises(WrongPhaseError):
        store.open_ratification_checkpoint(
            run.id,
            artifact_kind="spec",
            artifact_name=SPEC_ARTIFACT_NAME,
            content_text=SPEC_TEXT,
            checkpoint_kind="grill",
            question=grill_question(2),
            options=GRILL,
            require_run_phase=INTERVIEW_PHASE,
            set_run_phase=RATIFICATION_PHASE,
        )
    assert len(store.list_artifacts(run.id)) == 1
    assert len(store.list_checkpoints(run.id)) == 1
    fetched = store.get_checkpoint(cp.id)
    assert fetched == cp
    assert store.get_checkpoint(cp.id + 1000) is None


# --- grill decisions ---------------------------------------------------------------------------


def test_grill_approve_queues_run_with_one_job_and_replay_is_idempotent(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    dsn = migrated_db_urls["service"]
    run, cp = _ratification_run(store, "20261207-approve")
    decided, applied = _approve(store, cp.id)
    assert applied is True
    assert decided.status == "resolved" and decided.decision_text == "approve"
    current = store.get_run_by_id(run.id)
    assert current is not None
    assert (current.status, current.phase) == ("queued", "queued")
    assert _active_jobs(dsn, run.id) == 1

    replayed, replay_applied = _approve(store, cp.id)
    assert replay_applied is False
    assert replayed.status == "resolved"
    assert _kinds(store, run.id).count("checkpoint_decide") == 1
    assert _active_jobs(dsn, run.id) == 1


def test_grill_revise_reopens_interview_without_job(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    run, cp = _ratification_run(store, "20261207-revise")
    decided, applied = store.decide_checkpoint(
        cp.id,
        decision_text="revise",
        source="web",
        enqueue=False,
        require_run_phase=RATIFICATION_PHASE,
        set_run_status="awaiting_human",
        set_run_phase=INTERVIEW_PHASE,
    )
    assert applied is True and decided.decision_text == "revise"
    current = store.get_run_by_id(run.id)
    assert current is not None
    assert (current.status, current.phase) == ("awaiting_human", INTERVIEW_PHASE)
    assert _active_jobs(migrated_db_urls["service"], run.id) == 0


def test_grill_on_run_moved_off_ratification_raises_and_stays_open(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    run, cp = _ratification_run(store, "20261207-moved")
    store.update_run_state(run.id, phase=INTERVIEW_PHASE)
    with pytest.raises(WrongPhaseError):
        _approve(store, cp.id)
    still = store.get_checkpoint(cp.id)
    assert still is not None and still.status == "open"
    assert "checkpoint_decide" not in _kinds(store, run.id)
    assert _active_jobs(migrated_db_urls["service"], run.id) == 0
    current = store.get_run_by_id(run.id)
    assert current is not None and current.phase == INTERVIEW_PHASE


def test_non_grill_checkpoint_without_new_kwargs_behaves_as_before(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    project = _project(store)
    run = store.create_run(
        slug="20261207-routine",
        project_id=project.id,
        title="Routine",
        workflow="build-review-cold",
        enqueue=False,
    )
    cp = store.create_checkpoint(
        run_id=run.id,
        kind="routine",
        question="Proceed?",
        options=(CheckpointOption(1, "Proceed", "Go on"), CheckpointOption(2, "hold", "Wait")),
    )
    decided, applied = store.decide_checkpoint(cp.id, decision_text=" proceed ", source="mcp")
    assert applied is True
    assert decided.decision_text == "Proceed"
    assert _active_jobs(migrated_db_urls["service"], run.id) == 1
    current = store.get_run_by_id(run.id)
    assert current is not None
    assert (current.status, current.phase) == ("queued", "queued")


# --- cancel ------------------------------------------------------------------------------------


@pytest.mark.parametrize("at_ratification", [False, True])
def test_cancel_intake_run_closes_supersedes_and_never_enqueues(
    store: PostgresStore, migrated_db_urls: dict[str, str], at_ratification: bool
) -> None:
    dsn = migrated_db_urls["service"]
    if at_ratification:
        run, cp = _ratification_run(store, "20261207-cancel-ratify")
    else:
        run = _interview_run(store, "20261207-cancel-interview")
    cancelled = store.cancel_intake_run(
        run.id, intake_phases=INTAKE_PHASES, source="mcp", actor="operator"
    )
    assert cancelled is not None
    assert (cancelled.status, cancelled.phase) == ("cancelled", "cancelled")
    assert cancelled.closed_at is not None
    cancels = [c for c in store.list_commands(run.id) if c.kind == "cancel"]
    assert len(cancels) == 1 and cancels[0].processed_at is not None
    assert store.list_checkpoints(run.id, open_only=True) == []
    assert _active_jobs(dsn, run.id) == 0

    if at_ratification:
        superseded = store.get_checkpoint(cp.id)
        assert superseded is not None and superseded.status == "superseded"
        for _ in range(2):
            after, applied = _approve(store, cp.id)
            assert applied is False and after.status == "superseded"
            assert _active_jobs(dsn, run.id) == 0
            still = store.get_run_by_id(run.id)
            assert still is not None and still.status == "cancelled"


def test_cancel_intake_run_outside_intake_returns_none_and_writes_nothing(
    store: PostgresStore,
) -> None:
    project = _project(store)
    run = store.create_run(
        slug="20261207-cancel-queued",
        project_id=project.id,
        title="Direct build",
        workflow="build-review-cold",
    )
    before = store.get_run_by_id(run.id)
    result = store.cancel_intake_run(
        run.id, intake_phases=INTAKE_PHASES, source="mcp", actor="operator"
    )
    assert result is None
    assert store.get_run_by_id(run.id) == before
    assert _kinds(store, run.id) == ["dispatch"]


# --- job parking -------------------------------------------------------------------------------


def test_complete_job_without_requeue_parks_while_default_requeues(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    dsn = migrated_db_urls["service"]
    run = _interview_run(store, "20261207-park")
    # A stray job on an intake run: its dispatch command stays unprocessed.
    assert store.enqueue_job(run.id) is True
    leased = store.claim_next_job(worker_id="worker-a")
    assert leased is not None and leased.run_id == run.id
    assert store.complete_job(leased.job_id, worker_id="worker-a", requeue_unprocessed=False)
    assert _active_jobs(dsn, run.id) == 0
    with psycopg.connect(dsn) as conn:
        row = conn.execute(
            "select status from bureau.worker_jobs where id = %s", (leased.job_id,)
        ).fetchone()
    assert row is not None and row[0] == "done"

    # Default keeps today's behaviour: an unprocessed command re-enqueues the run.
    assert store.enqueue_job(run.id) is True
    again = store.claim_next_job(worker_id="worker-a")
    assert again is not None
    assert store.complete_job(again.job_id, worker_id="worker-a")
    assert _active_jobs(dsn, run.id) == 1


# --- lock order --------------------------------------------------------------------------------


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
    raise AssertionError("decide_checkpoint never blocked on the held run lock")


def test_decide_checkpoint_locks_run_before_checkpoint(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    """Deterministic probe: while the run row is held elsewhere, decide must not yet hold the
    checkpoint row. A checkpoint-first lock order makes the NOWAIT probe fail."""
    dsn = migrated_db_urls["service"]
    run, cp = _ratification_run(store, "20261207-lock-probe")
    with psycopg.connect(dsn) as holder:
        holder.execute("select id from bureau.runs where id = %s for no key update", (run.id,))
        with ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(_approve, store, cp.id)
            try:
                _wait_for_lock_waiter(dsn)
                with psycopg.connect(dsn) as prober:
                    prober.execute(
                        "select id from bureau.checkpoints where id = %s for update nowait",
                        (cp.id,),
                    )
                    prober.rollback()
            finally:
                holder.rollback()
            _, applied = fut.result(timeout=10)
    assert applied is True


def test_concurrent_approve_and_cancel_never_deadlock(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    dsn = migrated_db_urls["service"]
    for idx in range(8):
        run, cp = _ratification_run(store, f"20261207-race-{idx}")
        barrier = threading.Barrier(2)

        def approve(cp_id: int = cp.id, b: threading.Barrier = barrier) -> bool:
            b.wait(timeout=5)
            return _approve(store, cp_id)[1]

        def cancel(run_id: int = run.id, b: threading.Barrier = barrier) -> bool:
            b.wait(timeout=5)
            return (
                store.cancel_intake_run(
                    run_id, intake_phases=INTAKE_PHASES, source="web", actor="operator"
                )
                is not None
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            approve_fut = pool.submit(approve)
            cancel_fut = pool.submit(cancel)
            approved = approve_fut.result(timeout=15)
            cancelled = cancel_fut.result(timeout=15)

        assert approved != cancelled, "exactly one of approve and cancel may apply"
        final_run = store.get_run_by_id(run.id)
        final_cp = store.get_checkpoint(cp.id)
        assert final_run is not None and final_cp is not None
        if approved:
            assert (final_run.status, final_run.phase) == ("queued", "queued")
            assert final_cp.status == "resolved"
            assert _active_jobs(dsn, run.id) == 1
        else:
            assert (final_run.status, final_run.phase) == ("cancelled", "cancelled")
            assert final_cp.status == "superseded"
            assert _active_jobs(dsn, run.id) == 0
