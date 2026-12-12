"""DB-free checks of what the control plane hands the store.

The live-Postgres suite (`test_interviews_service.py`) proves the end states. These pin the store
calls that carry them, against a recording stub, so they run without Postgres: the grill decision
reaches the store normalised with its phase transition, steering on an intake run never asks for
a job, cancel takes the guarded store write first, a blank decision fails before any read, and
finish_interview refuses a run_create run on its unlocked phase pre-check.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast

import pytest

from bureau.exceptions import InvalidRequestError, NotFoundError, WrongPhaseError
from bureau.models import Checkpoint, CheckpointKind, CheckpointOption, Command, Run
from bureau.repositories.protocols import Store
from bureau.services import control_plane, interviews

NOW = datetime(2026, 12, 7, tzinfo=UTC)


def _run(phase: str, status: str = "awaiting_human") -> Run:
    return Run(
        id=7,
        slug="20261207-stub",
        project_id=1,
        project_slug="atlas-service",
        campaign_id=None,
        title="Usage export",
        workflow="build-review-cold",
        status=cast(Any, status),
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


def _checkpoint(kind: CheckpointKind) -> Checkpoint:
    return Checkpoint(
        id=11,
        run_id=7,
        seq_no=1,
        kind=kind,
        status="open",
        artifact_version_id=None,
        question="?",
        options=(CheckpointOption(1, "approve", "Approve"),),
        signals=(),
        decision_text=None,
        decided_source=None,
        raised_at=NOW,
        resolved_at=None,
    )


class _RecordingStore:
    """Answers the few reads the control plane makes and records every write's arguments."""

    def __init__(
        self,
        *,
        run: Run | None = None,
        checkpoint: Checkpoint | None = None,
        cancel_result: Run | None = None,
    ) -> None:
        self.run = run
        self.checkpoint = checkpoint
        self.cancel_result = cancel_result
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def get_run_by_slug(self, slug: str) -> Run | None:
        self.calls.append(("get_run_by_slug", {"slug": slug}))
        return self.run

    def get_run_by_id(self, run_id: int) -> Run | None:
        return self.run

    def get_checkpoint(self, checkpoint_id: int) -> Checkpoint | None:
        self.calls.append(("get_checkpoint", {"checkpoint_id": checkpoint_id}))
        return self.checkpoint

    def decide_checkpoint(self, checkpoint_id: int, **kwargs: Any) -> tuple[Checkpoint, bool]:
        self.calls.append(("decide_checkpoint", {"checkpoint_id": checkpoint_id, **kwargs}))
        if self.checkpoint is None:
            raise NotFoundError("checkpoint not found")
        return self.checkpoint, True

    def append_command(self, **kwargs: Any) -> Command:
        self.calls.append(("append_command", kwargs))
        return Command(
            id=1,
            run_id=kwargs["run_id"],
            source=kwargs["source"],
            kind=kwargs["kind"],
            actor=kwargs.get("actor", "operator"),
            body_text=kwargs["body_text"],
            processed_at=None,
            created_at=NOW,
        )

    def cancel_intake_run(self, run_id: int, **kwargs: Any) -> Run | None:
        self.calls.append(("cancel_intake_run", {"run_id": run_id, **kwargs}))
        return self.cancel_result

    def named(self, name: str) -> list[dict[str, Any]]:
        return [kwargs for call, kwargs in self.calls if call == name]


def _store(stub: _RecordingStore) -> Store:
    # Safe: each test drives only the Store methods the stub implements; any other call fails
    # loudly with AttributeError.
    return cast(Store, stub)


# --- grill routing -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "key", "enqueue", "status", "phase"),
    [
        ("  APPROVE ", "approve", True, "queued", "queued"),
        ("Revise", "revise", False, "awaiting_human", "interview"),
    ],
)
def test_grill_decision_reaches_the_store_normalised_with_its_transition(
    raw: str, key: str, enqueue: bool, status: str, phase: str
) -> None:
    stub = _RecordingStore(checkpoint=_checkpoint("grill"))
    control_plane.decide_checkpoint(_store(stub), checkpoint_id=11, decision=raw, source="mcp")
    [call] = stub.named("decide_checkpoint")
    assert call["decision_text"] == key
    assert call["enqueue"] is enqueue
    assert call["require_run_phase"] == "spec_ratification"
    assert (call["set_run_status"], call["set_run_phase"]) == (status, phase)


def test_grill_hold_is_refused_before_the_store_decides() -> None:
    stub = _RecordingStore(checkpoint=_checkpoint("grill"))
    with pytest.raises(InvalidRequestError):
        control_plane.decide_checkpoint(
            _store(stub), checkpoint_id=11, decision="hold", source="mcp"
        )
    assert stub.named("decide_checkpoint") == []


def test_non_grill_checkpoint_takes_todays_path() -> None:
    stub = _RecordingStore(checkpoint=_checkpoint("external_action"))
    control_plane.decide_checkpoint(
        _store(stub), checkpoint_id=11, decision="  hold ", source="web", actor="robot"
    )
    [call] = stub.named("decide_checkpoint")
    assert call == {
        "checkpoint_id": 11,
        "decision_text": "hold",
        "source": "web",
        "actor": "robot",
        "enqueue": True,
        "delivery_key": None,
    }


def test_blank_decision_fails_before_any_store_read() -> None:
    stub = _RecordingStore(checkpoint=None)
    with pytest.raises(InvalidRequestError):
        control_plane.decide_checkpoint(
            _store(stub), checkpoint_id=987654, decision="   ", source="mcp"
        )
    assert stub.calls == []


def test_missing_checkpoint_is_not_found() -> None:
    stub = _RecordingStore(checkpoint=None)
    with pytest.raises(NotFoundError):
        control_plane.decide_checkpoint(
            _store(stub), checkpoint_id=987654, decision="approve", source="mcp"
        )


# --- steering tools on intake runs -------------------------------------------------------------


@pytest.mark.parametrize(("phase", "enqueue"), [
    ("interview", False),
    ("spec_ratification", False),
    ("coding", True),
])
def test_run_message_enqueues_only_outside_intake(phase: str, enqueue: bool) -> None:
    stub = _RecordingStore(run=_run(phase))
    control_plane.send_run_message(
        _store(stub), run_slug="20261207-stub", message=" Keep it small. ", source="mcp"
    )
    [call] = stub.named("append_command")
    assert call["enqueue"] is enqueue
    assert call["body_text"] == "Keep it small."


@pytest.mark.parametrize(
    ("action", "value"),
    [("pause", ""), ("resume", ""), ("set_full_tilt", "true"), ("shift_workflow", "bug-fix")],
)
@pytest.mark.parametrize(("phase", "enqueue"), [("interview", False), ("queued", True)])
def test_non_cancel_updates_enqueue_only_outside_intake(
    action: str, value: str, phase: str, enqueue: bool
) -> None:
    stub = _RecordingStore(run=_run(phase))
    control_plane.update_run(
        _store(stub), run_slug="20261207-stub", action=action, source="mcp", value=value
    )
    [call] = stub.named("append_command")
    assert call["enqueue"] is enqueue
    assert stub.named("cancel_intake_run") == []


def test_cancel_in_intake_is_the_guarded_store_write_only() -> None:
    cancelled = _run("cancelled", status="cancelled")
    stub = _RecordingStore(run=_run("spec_ratification"), cancel_result=cancelled)
    result = control_plane.update_run(
        _store(stub), run_slug="20261207-stub", action="cancel", source="web", actor="robot"
    )
    assert result is cancelled
    [call] = stub.named("cancel_intake_run")
    assert call == {
        "run_id": 7,
        "intake_phases": frozenset({"interview", "spec_ratification"}),
        "source": "web",
        "actor": "robot",
    }
    assert stub.named("append_command") == []


def test_cancel_after_the_run_left_intake_falls_through_to_the_worker_path() -> None:
    # Read as intake, but approved before the guarded write: the store returns None.
    stub = _RecordingStore(run=_run("interview"), cancel_result=None)
    control_plane.update_run(_store(stub), run_slug="20261207-stub", action="cancel", source="mcp")
    [call] = stub.named("append_command")
    assert (call["kind"], call["enqueue"]) == ("cancel", True)


# --- finish_interview phase pre-check ----------------------------------------------------------


def test_finish_interview_on_a_run_create_run_is_wrong_phase_before_any_other_read() -> None:
    # run_create leaves an all-direct run in "queued" with no interview. The unlocked pre-check
    # refuses it; the stub has no decision or artifact reads, so a missing check fails loudly.
    stub = _RecordingStore(run=_run("queued", status="queued"))
    with pytest.raises(WrongPhaseError):
        interviews.finish_interview(_store(stub), run_slug="20261207-stub")
    assert [call for call, _ in stub.calls] == ["get_run_by_slug"]
