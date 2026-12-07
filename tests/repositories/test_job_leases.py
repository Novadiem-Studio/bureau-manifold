"""Concurrent lease queue and repository invariants (AC-1).

Proves `FOR UPDATE SKIP LOCKED` + `worker_jobs_active_run_idx` never double-leases a run across
concurrent workers, deduplicates burst enqueues while a job is pending/leased, and reaps expired
leases cleanly.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from bureau.models import ProjectGate
from bureau.repositories.postgres import PostgresStore

pytestmark = pytest.mark.postgres


def test_concurrent_workers_never_double_lease_a_run(store: PostgresStore) -> None:
    project = store.upsert_project(
        slug="atlas-core",
        github_repo="acme-org/atlas-core",
        gates=(ProjectGate(name="unit", command="pytest"),),
        stack_tags=("python",),
    )

    runs = [
        store.create_run(
            slug=f"20261206-run-{idx}",
            project_id=project.id,
            title=f"Implement task {idx}",
            workflow="build-review-cold",
        )
        for idx in range(5)
    ]
    expected_run_ids = {r.id for r in runs}

    # Bursting duplicate commands while jobs are still pending must not enqueue duplicate jobs
    for r in runs:
        assert store.enqueue_job(r.id) is False
        store.append_command(
            run_id=r.id,
            source="mcp",
            kind="message",
            body_text="Additional operator note",
            enqueue=True,
        )

    barrier = threading.Barrier(8)

    def worker_claim(worker_idx: int) -> list[int]:
        barrier.wait(timeout=5)
        claimed: list[int] = []
        while True:
            job = store.claim_next_job(worker_id=f"worker-{worker_idx}", lease_seconds=120)
            if job is None:
                break
            claimed.append(job.run_id)
        return claimed

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(worker_claim, range(8)))

    all_claimed = [run_id for sublist in results for run_id in sublist]
    assert len(all_claimed) == 5, "each run must be leased at most once"
    assert set(all_claimed) == expected_run_ids


def test_expired_lease_reaping_closes_orphaned_started_spawns(store: PostgresStore) -> None:
    project = store.upsert_project(
        slug="beacon-api",
        github_repo="acme-org/beacon-api",
    )
    run = store.create_run(
        slug="20261206-lease-expiry",
        project_id=project.id,
        title="Verify lease reaper",
        workflow="build-review-cold",
    )

    # Lease with -5s expiry so it is immediately expired in Postgres clock
    leased = store.claim_next_job(worker_id="dead-worker", lease_seconds=-5)
    assert leased is not None
    assert leased.run_id == run.id

    spawn = store.start_spawn(
        run_id=run.id,
        role="mage",
        host="claude",
        configured_model="sonnet",
        actual_model="sonnet",
        attempt_no=1,
    )
    assert spawn.status == "started"

    reaped = store.reap_expired_leases()
    assert reaped == 1

    spawns = store.list_spawns(run.id)
    assert len(spawns) == 1
    assert spawns[0].status == "terminated"
    assert spawns[0].ended_at is not None

    # Another worker can now claim the re-queued job cleanly
    reclaimed = store.claim_next_job(worker_id="live-worker", lease_seconds=120)
    assert reclaimed is not None
    assert reclaimed.job_id == leased.job_id
    assert reclaimed.attempts == 2

    # Stale worker fencing: dead-worker cannot close or clobber live-worker's active lease
    assert store.complete_job(reclaimed.job_id, worker_id="dead-worker") is False
    assert store.fail_job(reclaimed.job_id, "stale", worker_id="dead-worker") is False

    # Stale finish_spawn cannot overwrite already-reaped 'terminated' spawn status
    fenced_spawn = store.finish_spawn(spawn.id, status="complete")
    assert fenced_spawn.status == "terminated"

    # Mid-lease command arrival: appending a command while leased re-enqueues a pending job
    # atomically when live-worker completes its current job
    store.append_command(
        run_id=run.id,
        source="mcp",
        kind="pause",
        body_text="pause",
        enqueue=True,
    )
    assert store.complete_job(reclaimed.job_id, worker_id="live-worker") is True

    follow_up = store.claim_next_job(worker_id="live-worker", lease_seconds=120)
    assert follow_up is not None
    assert follow_up.run_id == run.id
    assert store.complete_job(follow_up.job_id, worker_id="live-worker") is True
