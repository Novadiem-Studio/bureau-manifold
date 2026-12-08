"""DB-free checks of the checkpoint-open notification (R-4, D-10, project AC-6).

Each site that opens a checkpoint sends exactly one card, and only after the run state write:
the store and the notifier append to one shared call log, so the order is read straight off it.
The merge-gate site (`awaiting_merge_approval`) needs a real worker pass and is pinned on
Postgres in `tests/api/test_mcp_and_e2e_build_review_cold.py`; the source check here keeps all
three worker sites on the one helper.
"""

from __future__ import annotations

import ast
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from fastapi.testclient import TestClient

from bureau.api.app import create_app
from bureau.models import (
    ArtifactVersion,
    Checkpoint,
    CheckpointOption,
    Project,
    Run,
    RunDecision,
)
from bureau.repositories.protocols import Store
from bureau.rules.interview import SPEC_SLOTS
from bureau.services import interviews
from bureau.worker.git_ops import GitWorktreeManager
from bureau.worker.github_delivery import DeliveryTransport
from bureau.worker.runner import StepWorker
from tests.worker.test_intake_guard_unit import _NoSpawnProvider, _run

RUNNER = Path(__file__).resolve().parents[2] / "src" / "bureau" / "worker" / "runner.py"
NOW = datetime(2026, 12, 7, tzinfo=UTC)

Log = list[tuple[str, Any]]


def _checkpoint(cp_id: int, **overrides: Any) -> Checkpoint:
    base = Checkpoint(
        id=cp_id,
        run_id=7,
        seq_no=cp_id,
        kind="external_action",
        status="open",
        artifact_version_id=None,
        question="?",
        options=(),
        signals=(),
        decision_text=None,
        decided_source=None,
        raised_at=NOW,
        resolved_at=None,
    )
    return replace(base, **overrides)


class _RecordingNotifier:
    def __init__(self, log: Log) -> None:
        self.log = log

    def checkpoint_opened(self, run: Run, checkpoint: Checkpoint) -> None:
        self.log.append(("checkpoint_opened", (run, checkpoint)))


class _RecordingStore:
    """The few Store methods the checkpoint sites call; every write lands in the shared log and
    returns a fresh object, so the test can tell which one the notifier got."""

    def __init__(self, log: Log, *, run: Run, checkpoints: list[Checkpoint] | None = None) -> None:
        self.log = log
        self.run = run
        self.checkpoints = checkpoints or []
        self.next_cp_id = 500

    def list_checkpoints(self, run_id: int, *, open_only: bool = False) -> list[Checkpoint]:
        return list(self.checkpoints)

    def create_checkpoint(self, **kwargs: Any) -> Checkpoint:
        self.next_cp_id += 1
        cp = _checkpoint(
            self.next_cp_id,
            kind=kwargs["kind"],
            question=kwargs["question"],
            options=tuple(kwargs.get("options", ())),
            signals=tuple(kwargs.get("signals", ())),
            artifact_version_id=kwargs.get("artifact_version_id"),
        )
        self.log.append(("create_checkpoint", cp))
        return cp

    def update_run_state(self, run_id: int, **kwargs: Any) -> Run:
        assert run_id == self.run.id
        updated = replace(self.run, **kwargs)
        self.run = updated
        self.log.append(("update_run_state", updated))
        return updated


def _worker(store: _RecordingStore, log: Log, tmp_path: Path) -> StepWorker:
    # Safe casts: these paths call only the stub's Store methods, and never reach delivery.
    return StepWorker(
        worker_id="worker-stub",
        store=cast(Store, store),
        provider=_NoSpawnProvider(),
        git_manager=GitWorktreeManager(
            mirrors_root=tmp_path / "mirrors", worktrees_root=tmp_path / "worktrees"
        ),
        delivery=cast(DeliveryTransport, object()),
        lease_seconds=0,
        notifier=_RecordingNotifier(log),
    )


def _assert_one_card_after_the_state_write(log: Log) -> tuple[Run, Checkpoint]:
    assert [name for name, _ in log] == [
        "create_checkpoint",
        "update_run_state",
        "checkpoint_opened",
    ]
    created, updated, (run, cp) = log[0][1], log[1][1], log[2][1]
    assert run is updated
    assert cp is created
    return run, cp


def test_escalation_park_sends_one_card_after_awaiting_adjudication(tmp_path: Path) -> None:
    log: Log = []
    store = _RecordingStore(log, run=replace(_run("coding"), status="running"))
    _worker(store, log, tmp_path)._park_for_human_escalation(
        store.run, question="Cold Challenger blocked diff after 3 attempt(s). Adjudicate?"
    )
    run, cp = _assert_one_card_after_the_state_write(log)
    assert (run.status, run.phase) == ("awaiting_human", "awaiting_adjudication")
    assert cp.kind == "genuine_fork"
    assert [o.option_key for o in cp.options] == ["retry", "cancel"]
    assert cp.signals == (1,)


def test_merge_hold_sends_one_card_after_held_before_merge(tmp_path: Path) -> None:
    log: Log = []
    held = _checkpoint(
        41,
        status="resolved",
        artifact_version_id=9,
        question="Approve merge commit (--merge) for PR #1 at HEAD 0123abcd?",
        options=(
            CheckpointOption(1, "approve", "Approve and merge commit (--merge)"),
            CheckpointOption(2, "hold", "Hold PR open without merging"),
        ),
        decision_text="hold",
        decided_source="mcp",
        resolved_at=NOW,
    )
    store = _RecordingStore(log, run=replace(_run("queued"), status="running"), checkpoints=[held])
    project = cast(Project, object())  # Safe: the hold branch returns before reading it.
    _worker(store, log, tmp_path)._handle_merge_decision(
        store.run, project, heartbeat=cast(Any, object())
    )
    run, cp = _assert_one_card_after_the_state_write(log)
    assert (run.status, run.phase) == ("paused", "held_before_merge")
    assert cp.kind == "external_action"
    assert (cp.question, cp.options, cp.artifact_version_id) == (
        held.question,
        held.options,
        held.artifact_version_id,
    )


class _InterviewStore:
    """Answers `finish_interview`'s reads and logs the atomic ratification write and re-read.
    It has no `enqueue_job` or `append_command`: any enqueue fails with AttributeError."""

    def __init__(self, log: Log) -> None:
        self.log = log
        self.run = _run("interview")

    def get_run_by_slug(self, slug: str) -> Run | None:
        return self.run if slug == self.run.slug else None

    def list_run_decisions(self, run_id: int) -> list[RunDecision]:
        return [
            RunDecision(
                id=i, run_id=run_id, decision_key=s, decision_value=f"{s} answer", created_at=NOW
            )
            for i, s in enumerate(SPEC_SLOTS, start=1)
        ]

    def get_artifact(self, run_id: int, **kwargs: Any) -> ArtifactVersion | None:
        return None

    def open_ratification_checkpoint(
        self, run_id: int, **kwargs: Any
    ) -> tuple[ArtifactVersion, Checkpoint]:
        spec = ArtifactVersion(
            id=3,
            run_id=run_id,
            kind="spec",
            name=kwargs["artifact_name"],
            version_no=1,
            sha256="0" * 64,
            content_text=kwargs["content_text"],
            git_base_sha=None,
            git_head_sha=None,
            created_by_spawn_id=None,
            created_at=NOW,
        )
        cp = _checkpoint(
            61,
            kind=kwargs["checkpoint_kind"],
            question=kwargs["question"],
            options=tuple(kwargs["options"]),
            artifact_version_id=3,
        )
        self.run = replace(self.run, phase=kwargs["set_run_phase"])
        self.log.append(("open_ratification_checkpoint", cp))
        return spec, cp

    def get_run_by_id(self, run_id: int) -> Run | None:
        reread = replace(self.run)
        self.log.append(("get_run_by_id", reread))
        return reread


def test_interview_finish_sends_one_card_for_the_grill_after_the_re_read() -> None:
    log: Log = []
    store = _InterviewStore(log)
    finished = interviews.finish_interview(
        cast(Store, store), run_slug=store.run.slug, notifier=_RecordingNotifier(log)
    )
    assert [name for name, _ in log] == [
        "open_ratification_checkpoint",
        "get_run_by_id",
        "checkpoint_opened",
    ]
    created, reread, (run, cp) = log[0][1], log[1][1], log[2][1]
    assert run is reread and run is finished.run
    assert cp is created and cp is finished.checkpoint
    assert (run.status, run.phase) == ("awaiting_human", "spec_ratification")
    assert cp.kind == "grill"


def test_interview_finish_without_a_notifier_sends_nothing() -> None:
    log: Log = []
    store = _InterviewStore(log)
    interviews.finish_interview(cast(Store, store), run_slug=store.run.slug)
    assert [name for name, _ in log] == ["open_ratification_checkpoint", "get_run_by_id"]


def test_rest_interview_finish_passes_the_app_notifier_through() -> None:
    log: Log = []
    store = _InterviewStore(log)
    app = create_app(cast(Store, store), notifier=_RecordingNotifier(log))
    client = TestClient(app, base_url="https://api.thebureau.invalid")
    resp = client.post(f"/v1/interviews/{store.run.slug}/finish")
    assert resp.status_code == 200, resp.text
    assert [name for name, _ in log].count("checkpoint_opened") == 1


def test_mcp_interview_finish_passes_the_app_notifier_through() -> None:
    log: Log = []
    store = _InterviewStore(log)
    app = create_app(cast(Store, store), notifier=_RecordingNotifier(log))
    call = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "interview_finish", "arguments": {"run_slug": store.run.slug}},
    }
    with TestClient(app, base_url="https://mcp.thebureau.invalid") as client:
        resp = client.post(
            "/",
            content=json.dumps(call),
            headers={
                "accept": "application/json, text/event-stream",
                "content-type": "application/json",
            },
        )
    assert resp.status_code == 200, resp.text
    assert resp.json()["result"].get("isError") is not True
    assert [name for name, _ in log].count("checkpoint_opened") == 1


def test_runner_opens_checkpoints_only_through_the_one_helper() -> None:
    source = RUNNER.read_text(encoding="utf-8")
    assert source.count("self._store.create_checkpoint(") == 1
    tree = ast.parse(source)
    owners: list[str] = []
    for fn in ast.walk(tree):
        if not isinstance(fn, ast.FunctionDef):
            continue
        for node in ast.walk(fn):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "create_checkpoint"
            ):
                owners.append(fn.name)
    assert owners == ["_open_checkpoint"]
