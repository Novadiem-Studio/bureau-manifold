"""`StepWorker.step_once` sends each workflow to its driver (run-local AC-19).

DB-free: a stub store holds one leased job. The driver entry points are replaced by recorders,
so each test proves only where a run goes. The refusal tests leave the `bureau-lite`,
`code-review` and `bug-fix` drivers real and show each refuses a phase it does not own without
spawning.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest

from bureau.models import Command, LeasedJob, Project, Run, WorkflowId
from bureau.providers.base import ProviderResult, SpawnSpec
from bureau.repositories.protocols import Store
from bureau.worker.git_ops import GitWorktreeManager
from bureau.worker.github_delivery import DeliveryTransport
from bureau.worker.runner import StepWorker
from bureau.worker.workflows.bug_fix import UNKNOWN_PHASE as BUG_FIX_UNKNOWN_PHASE
from bureau.worker.workflows.bureau_lite import UNKNOWN_PHASE
from bureau.worker.workflows.code_review import UNKNOWN_PHASE as CODE_REVIEW_UNKNOWN_PHASE

NOW = datetime(2026, 12, 29, tzinfo=UTC)


def _run(workflow: WorkflowId, phase: str) -> Run:
    return Run(
        id=7,
        slug="20261229-dispatch",
        project_id=1,
        project_slug="atlas-service",
        campaign_id=None,
        title="Dispatch",
        workflow=workflow,
        status="running",
        phase=phase,
        runtime="claude",
        full_tilt=False,
        worktree_path=None,
        branch=None,
        base_sha=None,
        head_sha=None,
        issue_number=None,
        pr_number=None,
        created_at=NOW,
        updated_at=NOW,
        closed_at=None,
    )


class _Store:
    """The Store methods `step_once` reaches before and after a driver; nothing else."""

    def __init__(self, run: Run) -> None:
        self.run = run
        self.jobs = [LeasedJob(1, run.id, "worker-dispatch", NOW, 1)]
        self.completed: list[int] = []
        self.failed: list[str] = []
        self.spawn_starts = 0

    def reap_expired_leases(self) -> int:
        return 0

    def claim_next_job(self, *, worker_id: str, lease_seconds: int = 300) -> LeasedJob | None:
        return self.jobs.pop(0) if self.jobs else None

    def get_run_by_id(self, run_id: int) -> Run | None:
        return self.run

    def get_project_by_slug(self, slug: str) -> Project | None:
        return Project(
            id=1,
            slug="atlas-service",
            github_repo="acme-org/atlas-service",
            default_base_branch="main",
            allow_third_party_review=False,
            ci_covers_full_suite=False,
            gates=(),
            stack_tags=(),
            created_at=NOW,
        )

    def list_commands(self, run_id: int, *, unprocessed_only: bool = False) -> list[Command]:
        return []

    def mark_commands_processed(self, command_ids: Sequence[int]) -> None:
        return None

    def complete_job(self, job_id: int, **kwargs: Any) -> bool:
        self.completed.append(job_id)
        return True

    def fail_job(self, job_id: int, error_message: str, *, worker_id: str) -> bool:
        self.failed.append(error_message)
        return True

    def release_job_lease(self, job_id: int, *, worker_id: str) -> bool:
        return True

    def update_run_state(self, run_id: int, **kw: Any) -> Run:
        changes = {
            k: v
            for k, v in kw.items()
            if v is not None and k not in ("clear_worktree_path", "closed")
        }
        self.run = replace(self.run, **changes)
        return self.run

    def start_spawn(self, **kw: Any) -> Any:
        self.spawn_starts += 1
        raise AssertionError("no spawn expected")


class _NoProvider:
    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        raise AssertionError(f"no spawn expected, got {spec.role}")


def _worker(tmp_path: Path, store: _Store) -> StepWorker:
    return StepWorker(
        worker_id="worker-dispatch",
        store=cast(Store, store),
        provider=_NoProvider(),
        git_manager=GitWorktreeManager(
            mirrors_root=tmp_path / "mirrors", worktrees_root=tmp_path / "worktrees"
        ),
        delivery=cast(DeliveryTransport, object()),
        stage_root=tmp_path,
        lease_seconds=0,
    )


def _record_drivers(
    worker: StepWorker, monkeypatch: pytest.MonkeyPatch
) -> list[tuple[str, int]]:
    reached: list[tuple[str, int]] = []

    def recorder(name: str) -> Any:
        def record(run: Run, *_args: Any, **_kwargs: Any) -> None:
            reached.append((name, run.id))

        return record

    monkeypatch.setattr(worker._planning, "drive", recorder("planning"))
    monkeypatch.setattr(worker._bureau_lite, "drive", recorder("bureau-lite"))
    monkeypatch.setattr(worker._code_review, "drive", recorder("code-review"))
    monkeypatch.setattr(worker._bug_fix, "drive", recorder("bug-fix"))
    monkeypatch.setattr(worker, "_drive_build_review_cold", recorder("build-review-cold"))
    return reached


@pytest.mark.parametrize(
    ("workflow", "driver"),
    [
        ("feature", "planning"),
        ("execute-plan", "planning"),
        ("build-review-cold", "build-review-cold"),
        ("bureau-lite", "bureau-lite"),
        ("code-review", "code-review"),
        ("bug-fix", "bug-fix"),
    ],
)
def test_workflow_reaches_its_driver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, workflow: WorkflowId, driver: str
) -> None:
    store = _Store(_run(workflow, "queued"))
    worker = _worker(tmp_path, store)
    reached = _record_drivers(worker, monkeypatch)

    assert worker.step_once() is True
    assert reached == [(driver, 7)]
    assert store.completed == [1] and store.failed == []


def test_bureau_lite_driver_refuses_a_phase_it_does_not_own(tmp_path: Path) -> None:
    store = _Store(_run("bureau-lite", "cold_review"))
    worker = _worker(tmp_path, store)

    assert worker.step_once() is True
    assert store.failed == [UNKNOWN_PHASE]
    assert store.spawn_starts == 0
    assert (store.run.status, store.run.phase) == ("failed", "failed")


def test_code_review_driver_refuses_a_phase_it_does_not_own(tmp_path: Path) -> None:
    store = _Store(replace(_run("code-review", "cold_review"), branch="feat/ledger"))
    worker = _worker(tmp_path, store)

    assert worker.step_once() is True
    assert store.failed == [CODE_REVIEW_UNKNOWN_PHASE]
    assert store.spawn_starts == 0
    assert (store.run.status, store.run.phase) == ("failed", "failed")


def test_bug_fix_driver_refuses_a_phase_it_does_not_own(tmp_path: Path) -> None:
    store = _Store(_run("bug-fix", "risk_scan"))
    worker = _worker(tmp_path, store)

    assert worker.step_once() is True
    assert store.failed == [BUG_FIX_UNKNOWN_PHASE]
    assert store.spawn_starts == 0
    assert (store.run.status, store.run.phase) == ("failed", "failed")


@pytest.mark.parametrize(
    "workflow",
    ["feature", "execute-plan", "build-review-cold", "bureau-lite", "code-review", "bug-fix"],
)
def test_no_workflow_is_refused_as_milestone_3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, workflow: WorkflowId
) -> None:
    store = _Store(_run(workflow, "queued"))
    worker = _worker(tmp_path, store)
    reached = _record_drivers(worker, monkeypatch)

    assert worker.step_once() is True
    assert len(reached) == 1
    assert not any("Milestone 3" in message for message in store.failed)
    assert store.failed == []
