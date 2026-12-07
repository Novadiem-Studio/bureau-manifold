"""DB-free checks of the worker park guard and task inputs (D-13, D-14).

`test_intake_guard_and_brief.py` proves the end states on live Postgres. These pin the same
behaviour against a stub store so they run anywhere: the park completes without re-enqueueing
and never drains or spawns, and the brief keeps today's strip and empty-drop with the latest
approved spec in front.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest

from bureau.models import (
    ArtifactVersion,
    Checkpoint,
    CheckpointStatus,
    Command,
    CommandKind,
    LeasedJob,
    Project,
    Run,
)
from bureau.providers.base import ProviderResult, SpawnSpec
from bureau.repositories.protocols import Store
from bureau.worker.git_ops import GitWorktreeManager
from bureau.worker.github_delivery import DeliveryTransport
from bureau.worker.runner import StepWorker

NOW = datetime(2026, 12, 7, tzinfo=UTC)


def _run(phase: str) -> Run:
    return Run(
        id=7,
        slug="20261207-stub",
        project_id=1,
        project_slug="atlas-service",
        campaign_id=None,
        title="Usage export",
        workflow="build-review-cold",
        status="awaiting_human",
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


def _command(kind: CommandKind, body: str, cmd_id: int) -> Command:
    return Command(
        id=cmd_id,
        run_id=7,
        source="mcp",
        kind=kind,
        actor="operator",
        body_text=body,
        processed_at=None,
        created_at=NOW,
    )


def _grill(seq_no: int, status: CheckpointStatus, decision: str | None, art: int) -> Checkpoint:
    return Checkpoint(
        id=100 + seq_no,
        run_id=7,
        seq_no=seq_no,
        kind="grill",
        status=status,
        artifact_version_id=art,
        question="?",
        options=(),
        signals=(),
        decision_text=decision,
        decided_source="mcp" if decision else None,
        raised_at=NOW,
        resolved_at=NOW if decision else None,
    )


def _spec(art_id: int, text: str) -> ArtifactVersion:
    return ArtifactVersion(
        id=art_id,
        run_id=7,
        kind="spec",
        name="spec.md",
        version_no=art_id,
        sha256="0" * 64,
        content_text=text,
        git_base_sha=None,
        git_head_sha=None,
        created_by_spawn_id=None,
        created_at=NOW,
    )


class _StubStore:
    def __init__(
        self,
        *,
        run: Run,
        commands: list[Command] | None = None,
        checkpoints: list[Checkpoint] | None = None,
        artifacts: dict[int, ArtifactVersion] | None = None,
    ) -> None:
        self.run = run
        self.commands = commands or []
        self.checkpoints = checkpoints or []
        self.artifacts = artifacts or {}
        self.completed: list[dict[str, Any]] = []
        self.jobs = [LeasedJob(5, 7, "worker-stub", NOW, 1)]
        self.forbid_command_reads = False
        self.reread_run: Run | None = None
        self.run_reads = 0
        self.enqueued: list[int] = []

    def reap_expired_leases(self) -> int:
        return 0

    def claim_next_job(self, *, worker_id: str, lease_seconds: int = 300) -> LeasedJob | None:
        return self.jobs.pop() if self.jobs else None

    def get_run_by_id(self, run_id: int) -> Run | None:
        self.run_reads += 1
        if self.run_reads > 1 and self.reread_run is not None:
            return self.reread_run
        return self.run

    def enqueue_job(self, run_id: int) -> bool:
        self.enqueued.append(run_id)
        return True

    def complete_job(self, job_id: int, **kwargs: Any) -> bool:
        self.completed.append({"job_id": job_id, **kwargs})
        return True

    def list_commands(self, run_id: int, *, unprocessed_only: bool = False) -> list[Command]:
        if self.forbid_command_reads:
            raise AssertionError("the inbox drain ran on an intake run")
        return list(self.commands)

    def list_checkpoints(self, run_id: int, *, open_only: bool = False) -> list[Checkpoint]:
        return list(self.checkpoints)

    def get_artifact_by_id(self, artifact_id: int) -> ArtifactVersion | None:
        return self.artifacts.get(artifact_id)


class _NoSpawnProvider:
    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        raise AssertionError(f"no spawn expected, got {spec.role}")


def _worker(stub: _StubStore, tmp_path: Path) -> StepWorker:
    # Safe casts: the stub implements every Store method these paths call, and the delivery
    # transport is never reached; anything else fails loudly with AttributeError.
    return StepWorker(
        worker_id="worker-stub",
        store=cast(Store, stub),
        provider=_NoSpawnProvider(),
        git_manager=GitWorktreeManager(
            mirrors_root=tmp_path / "mirrors", worktrees_root=tmp_path / "worktrees"
        ),
        delivery=cast(DeliveryTransport, object()),
        lease_seconds=0,
    )


@pytest.mark.parametrize("phase", ["interview", "spec_ratification"])
def test_intake_job_is_parked_without_requeue_or_drain(phase: str, tmp_path: Path) -> None:
    # The drain would flip awaiting_human to running on this checkpoint_decide; never reached.
    stub = _StubStore(run=_run(phase), commands=[_command("checkpoint_decide", "revise", 1)])
    stub.forbid_command_reads = True
    assert _worker(stub, tmp_path).step_once() is True
    assert stub.completed == [
        {"job_id": 5, "worker_id": "worker-stub", "requeue_unprocessed": False}
    ]
    assert stub.enqueued == []


def test_park_reenqueues_when_approval_landed_during_the_lease(tmp_path: Path) -> None:
    # Approval committed while the stray job was leased, so its own enqueue was a no-op on the
    # partial unique index. The park's re-read sees the run out of intake and enqueues it.
    stub = _StubStore(run=_run("spec_ratification"))
    stub.reread_run = _run("queued")
    assert _worker(stub, tmp_path).step_once() is True
    assert stub.completed == [
        {"job_id": 5, "worker_id": "worker-stub", "requeue_unprocessed": False}
    ]
    assert stub.enqueued == [7]


def test_park_does_not_enqueue_while_the_run_is_still_in_intake(tmp_path: Path) -> None:
    stub = _StubStore(run=_run("spec_ratification"))
    stub.reread_run = _run("interview")
    assert _worker(stub, tmp_path).step_once() is True
    assert stub.run_reads == 2
    assert stub.enqueued == []


class _CancelledIntakeStore(_StubStore):
    """Adds what the post-park step touches: the re-enqueued job becomes claimable, the drain
    filters and marks commands, and any run-state write fails the test."""

    def __init__(self, *, run: Run, commands: list[Command]) -> None:
        super().__init__(run=run, commands=commands)
        self.processed: list[int] = []

    def enqueue_job(self, run_id: int) -> bool:
        self.enqueued.append(run_id)
        self.jobs.append(LeasedJob(6, run_id, "worker-stub", NOW, 1))
        return True

    def get_project_by_slug(self, slug: str) -> Project | None:
        return Project(
            id=1,
            slug=slug,
            github_repo="acme-org/atlas-service",
            default_base_branch="main",
            allow_third_party_review=False,
            ci_covers_full_suite=True,
            gates=(),
            stack_tags=(),
            created_at=NOW,
        )

    def list_commands(self, run_id: int, *, unprocessed_only: bool = False) -> list[Command]:
        return [
            c
            for c in self.commands
            if not unprocessed_only or (c.processed_at is None and c.id not in self.processed)
        ]

    def mark_commands_processed(self, command_ids: Sequence[int]) -> None:
        self.processed.extend(command_ids)

    def update_run_state(self, run_id: int, **kwargs: Any) -> Run:
        raise AssertionError(f"no run-state write expected, got {kwargs}")


class _NoGit:
    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"no git/worktree call expected, got {name}")


def test_cancelled_intake_runs_reenqueued_park_job_is_absorbed() -> None:
    # A stray job is leased while the run sits in spec_ratification; cancel_intake_run commits
    # during the lease (cancelled/cancelled, so the park's re-read sees a non-intake phase) and
    # the park enqueues one extra job. That job must end at the terminal-status branch: the run
    # stays cancelled, the drain only marks the leftover intake commands, no git, no spawn.
    cancelled = replace(_run("cancelled"), status="cancelled", closed_at=NOW)
    cancel_cmd = replace(_command("cancel", "cancel", 3), processed_at=NOW)
    stub = _CancelledIntakeStore(
        run=_run("spec_ratification"),
        commands=[
            _command("dispatch", "Export usage.", 1),
            _command("interview_turn", "Q: scope?\n\nA [scope]:\nonly billing", 2),
            cancel_cmd,
        ],
    )
    stub.reread_run = cancelled
    worker = StepWorker(
        worker_id="worker-stub",
        store=cast(Store, stub),
        provider=_NoSpawnProvider(),
        # Safe cast: any attribute access on _NoGit fails the test, which is the assertion.
        git_manager=cast(GitWorktreeManager, _NoGit()),
        delivery=cast(DeliveryTransport, object()),
        lease_seconds=0,
    )

    assert worker.step_once() is True
    assert stub.enqueued == [7]
    assert stub.completed == [
        {"job_id": 5, "worker_id": "worker-stub", "requeue_unprocessed": False}
    ]

    stub.run = cancelled
    assert worker.step_once() is True
    assert stub.completed[1:] == [{"job_id": 6, "worker_id": "worker-stub"}]
    assert stub.processed == [1, 2]
    assert stub.enqueued == [7]
    assert stub.jobs == []
    assert worker.step_once() is False


def test_task_inputs_strip_and_drop_empty_notes_in_order(tmp_path: Path) -> None:
    stub = _StubStore(
        run=_run("queued"),
        commands=[
            _command("dispatch", "  \n Build the widget.  \n", 1),
            _command("interview_turn", "Q: scope?\n\nA [scope]:\nonly billing", 2),
            _command("message", "   ", 3),
            _command("checkpoint_decide", "approve", 4),
            _command("message", "\tKeep it small. \n", 5),
        ],
    )
    worker = _worker(stub, tmp_path)
    assert worker._task_inputs(7) == (None, ["Build the widget.", "Keep it small."])
    assert worker._latest_task_brief(7) == "Build the widget.\n\nKeep it small."
    assert worker._cold_task_markdown(stub.run) == (
        "# Usage export\n\nBuild the widget.\n\nKeep it small.\n"
    )


def test_task_inputs_use_the_latest_approved_grill_spec(tmp_path: Path) -> None:
    stub = _StubStore(
        run=_run("queued"),
        commands=[_command("dispatch", "Export usage.", 1)],
        checkpoints=[
            _grill(1, "resolved", "approve", 1),
            _grill(2, "resolved", "revise", 2),
            _grill(3, "resolved", "approve", 3),
            _grill(4, "superseded", None, 4),
        ],
        artifacts={
            1: _spec(1, "# Spec: v1\n"),
            2: _spec(2, "# Spec: v2\n"),
            3: _spec(3, "# Spec: v3\n\n## Outcome\n\nReports.\n"),
            4: _spec(4, "# Spec: v4\n"),
        },
    )
    worker = _worker(stub, tmp_path)
    assert worker._task_inputs(7) == ("# Spec: v3\n\n## Outcome\n\nReports.\n", ["Export usage."])
    assert worker._latest_task_brief(7) == "# Spec: v3\n\n## Outcome\n\nReports.\n\nExport usage."
    assert worker._cold_task_markdown(stub.run) == (
        "# Spec: v3\n\n## Outcome\n\nReports.\n\nExport usage.\n"
    )


def test_task_inputs_ignore_a_grill_not_stored_as_the_exact_key(tmp_path: Path) -> None:
    stub = _StubStore(
        run=_run("queued"),
        commands=[_command("dispatch", "Export usage.", 1)],
        checkpoints=[_grill(1, "resolved", "APPROVE", 1)],
        artifacts={1: _spec(1, "# Spec: v1\n")},
    )
    assert _worker(stub, tmp_path)._task_inputs(7) == (None, ["Export usage."])
