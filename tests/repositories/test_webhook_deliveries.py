"""Webhook delivery claim-once contract (AC-1; R-2).

A delivery key is claimed in the same transaction as the command or checkpoint decision it
carries: concurrent replays apply once, and a failing effect rolls the claim back so the same
key can be retried.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from bureau.exceptions import DuplicateDeliveryError, InvalidRequestError, NotFoundError
from bureau.models import Checkpoint, CheckpointOption, Command, Run
from bureau.repositories.postgres import PostgresStore

pytestmark = pytest.mark.postgres

CONCURRENCY = 5
OPTIONS = (CheckpointOption(1, "approve", "Approve"), CheckpointOption(2, "hold", "Hold"))


def _count(dsn: str, query: str, params: tuple[object, ...] = ()) -> int:
    with psycopg.connect(dsn) as conn:
        row = conn.execute(query, params).fetchone()
    assert row is not None
    return int(row[0])


def _deliveries(dsn: str) -> list[str]:
    with psycopg.connect(dsn) as conn:
        rows = conn.execute(
            "select delivery_key from bureau.webhook_deliveries order by id"
        ).fetchall()
    return [str(r[0]) for r in rows]


def _commands(dsn: str, run_id: int, kind: str) -> int:
    return _count(
        dsn,
        "select count(*) from bureau.commands where run_id = %s and kind = %s",
        (run_id, kind),
    )


def _jobs(dsn: str, run_id: int) -> int:
    return _count(dsn, "select count(*) from bureau.worker_jobs where run_id = %s", (run_id,))


def _active_jobs(dsn: str, run_id: int) -> int:
    return _count(
        dsn,
        "select count(*) from bureau.worker_jobs"
        " where run_id = %s and status in ('pending', 'leased')",
        (run_id,),
    )


def _run(store: PostgresStore, slug: str, *, enqueue: bool) -> Run:
    project = store.upsert_project(slug="atlas-service", github_repo="acme-org/atlas-service")
    return store.create_run(
        slug=slug,
        project_id=project.id,
        title="Webhook delivery",
        workflow="build-review-cold",
        enqueue=enqueue,
    )


def _drain(store: PostgresStore, dsn: str, run_id: int) -> None:
    job = store.claim_next_job(worker_id="drain-worker")
    assert job is not None and job.run_id == run_id
    store.mark_commands_processed(
        [c.id for c in store.list_commands(run_id, unprocessed_only=True)]
    )
    assert store.complete_job(job.job_id, worker_id="drain-worker", requeue_unprocessed=False)
    assert _active_jobs(dsn, run_id) == 0


def _race[T](call: Callable[[], T]) -> list[T | DuplicateDeliveryError]:
    """Run `call` from CONCURRENCY threads released together. Only `DuplicateDeliveryError`
    is captured; any other exception (a plain `ConflictError` included) fails the test."""
    barrier = threading.Barrier(CONCURRENCY)

    def attempt(_: int) -> T | DuplicateDeliveryError:
        barrier.wait(timeout=5)
        try:
            return call()
        except DuplicateDeliveryError as exc:
            return exc

    with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
        return list(pool.map(attempt, range(CONCURRENCY)))


def test_concurrent_append_command_with_one_delivery_key_applies_once(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    dsn = migrated_db_urls["service"]
    run = _run(store, "20261207-dlv-message", enqueue=True)
    _drain(store, dsn, run.id)
    messages_before = _commands(dsn, run.id, "message")
    jobs_before = _jobs(dsn, run.id)

    results = _race(
        lambda: store.append_command(
            run_id=run.id,
            source="webhook",
            kind="message",
            body_text="Please also cover the export edge case",
            delivery_key="dlv-atlas-0001",
        )
    )

    applied = [r for r in results if isinstance(r, Command)]
    duplicates = [r for r in results if isinstance(r, DuplicateDeliveryError)]
    assert len(applied) == 1 and len(duplicates) == CONCURRENCY - 1
    assert _commands(dsn, run.id, "message") == messages_before + 1
    assert _deliveries(dsn) == ["dlv-atlas-0001"]
    assert _jobs(dsn, run.id) == jobs_before + 1
    assert _active_jobs(dsn, run.id) == 1


def test_concurrent_decide_checkpoint_with_one_delivery_key_applies_once(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    dsn = migrated_db_urls["service"]
    run = _run(store, "20261207-dlv-decide", enqueue=False)
    cp = store.create_checkpoint(
        run_id=run.id, kind="routine", question="Ship it?", options=OPTIONS
    )
    assert _jobs(dsn, run.id) == 0

    results = _race(
        lambda: store.decide_checkpoint(
            cp.id, decision_text="approve", source="webhook", delivery_key="dlv-atlas-0003"
        )
    )

    decided = [r for r in results if isinstance(r, tuple)]
    duplicates = [r for r in results if isinstance(r, DuplicateDeliveryError)]
    assert len(decided) == 1 and len(duplicates) == CONCURRENCY - 1
    checkpoint, applied = decided[0]
    assert applied is True
    assert (checkpoint.id, checkpoint.status, checkpoint.decision_text) == (
        cp.id,
        "resolved",
        "approve",
    )
    assert _commands(dsn, run.id, "checkpoint_decide") == 1
    assert _jobs(dsn, run.id) == 1
    assert _deliveries(dsn) == ["dlv-atlas-0003"]


def test_decide_missing_checkpoint_with_delivery_key_claims_nothing(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    with pytest.raises(NotFoundError):
        store.decide_checkpoint(
            987654, decision_text="approve", source="webhook", delivery_key="dlv-atlas-0004"
        )
    assert _deliveries(migrated_db_urls["service"]) == []


def test_failed_decision_frees_the_delivery_key_for_retry(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    dsn = migrated_db_urls["service"]
    run = _run(store, "20261207-dlv-retry", enqueue=False)
    cp = store.create_checkpoint(
        run_id=run.id, kind="routine", question="Ship it?", options=OPTIONS
    )
    commands_before = len(store.list_commands(run.id))
    jobs_before = _jobs(dsn, run.id)

    with pytest.raises(InvalidRequestError, match="checkpoint options"):
        store.decide_checkpoint(
            cp.id, decision_text="not-an-option", source="webhook", delivery_key="dlv-atlas-0002"
        )
    assert _deliveries(dsn) == []
    still_open: Checkpoint | None = store.get_checkpoint(cp.id)
    assert still_open is not None and still_open.status == "open"
    assert len(store.list_commands(run.id)) == commands_before
    assert _jobs(dsn, run.id) == jobs_before

    decided, applied = store.decide_checkpoint(
        cp.id, decision_text="approve", source="webhook", delivery_key="dlv-atlas-0002"
    )
    assert applied is True
    assert (decided.id, decided.status, decided.decision_text) == (cp.id, "resolved", "approve")
    assert _deliveries(dsn) == ["dlv-atlas-0002"]


def test_failed_append_frees_the_delivery_key_for_retry(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    dsn = migrated_db_urls["service"]
    # An unknown run_id fails the commands foreign key after the claim; _tx maps it to
    # InvalidRequestError and the claim rolls back with it.
    with pytest.raises(InvalidRequestError):
        store.append_command(
            run_id=987654,
            source="webhook",
            kind="message",
            body_text="Please also cover the export edge case",
            delivery_key="dlv-atlas-0005",
        )
    assert _deliveries(dsn) == []

    run = _run(store, "20261207-dlv-append-retry", enqueue=False)
    command = store.append_command(
        run_id=run.id,
        source="webhook",
        kind="message",
        body_text="Please also cover the export edge case",
        delivery_key="dlv-atlas-0005",
    )
    assert command.run_id == run.id
    assert _commands(dsn, run.id, "message") == 1
    assert _deliveries(dsn) == ["dlv-atlas-0005"]


def test_already_resolved_checkpoint_consumes_the_delivery_key(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    dsn = migrated_db_urls["service"]
    run = _run(store, "20261207-dlv-resolved", enqueue=False)
    cp = store.create_checkpoint(
        run_id=run.id, kind="routine", question="Ship it?", options=OPTIONS
    )
    store.decide_checkpoint(cp.id, decision_text="approve", source="web")
    decides_before = _commands(dsn, run.id, "checkpoint_decide")
    jobs_before = _jobs(dsn, run.id)

    resolved, applied = store.decide_checkpoint(
        cp.id, decision_text="hold", source="webhook", delivery_key="dlv-atlas-0006"
    )
    assert applied is False
    assert (resolved.status, resolved.decision_text) == ("resolved", "approve")
    assert _deliveries(dsn) == ["dlv-atlas-0006"]

    with pytest.raises(DuplicateDeliveryError):
        store.decide_checkpoint(
            cp.id, decision_text="hold", source="webhook", delivery_key="dlv-atlas-0006"
        )
    assert _deliveries(dsn) == ["dlv-atlas-0006"]
    assert _commands(dsn, run.id, "checkpoint_decide") == decides_before
    assert _jobs(dsn, run.id) == jobs_before
