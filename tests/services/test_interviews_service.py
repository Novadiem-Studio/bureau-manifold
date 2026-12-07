"""Interview service and intake guards against live Postgres (FR-11; AC-2, AC-4..AC-6, AC-10c).

Pins the properties that fail silently if wrong: zero jobs until grill approval, revise reopening
without a job, the steering tools never enqueuing an intake run, the cancel supersede and the
approve-after-cancel no-op, and external context text never reaching a table.
"""

from __future__ import annotations

import hashlib

import psycopg
import pytest

from bureau.exceptions import (
    InvalidRequestError,
    SpecIncompleteError,
    WrongPhaseError,
)
from bureau.models import Checkpoint, Run
from bureau.providers.external_context import (
    ExternalContext,
    ExternalContextBridge,
    NullExternalContextBridge,
)
from bureau.repositories.postgres import PostgresStore
from bureau.rules.interview import SPEC_SLOTS
from bureau.services import control_plane, interviews

pytestmark = pytest.mark.postgres

PROJECT = "atlas-service"
CANARY = "CANARY-external-context-7f3a91"


class _FakeBridge:
    """A configured bridge that returns fixed text and records each fetch."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.fetches: list[dict[str, str]] = []

    @property
    def configured(self) -> bool:
        return True

    def fetch_project_context(
        self,
        *,
        project_slug: str,
        github_repo: str,
        title: str,
        brief: str,
    ) -> ExternalContext | None:
        self.fetches.append(
            {
                "project_slug": project_slug,
                "github_repo": github_repo,
                "title": title,
                "brief": brief,
            }
        )
        return ExternalContext(text=self.text, truncated=False)

    def publish_promoted_lesson(
        self, *, run_slug: str, failure_signature: str, artifact_patched: str
    ) -> bool:
        _ = (run_slug, failure_signature, artifact_patched)
        return False

    def sync_work_item_status(self, *, run_slug: str, work_item_ref: str, status: str) -> bool:
        _ = (run_slug, work_item_ref, status)
        return False


def _count(dsn: str, sql: str, params: tuple[object, ...]) -> int:
    with psycopg.connect(dsn) as conn:
        row = conn.execute(sql, params).fetchone()
    assert row is not None
    return int(row[0])


def _active_jobs(dsn: str, run_id: int) -> int:
    return _count(
        dsn,
        "select count(*) from bureau.worker_jobs"
        " where run_id = %s and status in ('pending', 'leased')",
        (run_id,),
    )


def _start(
    store: PostgresStore,
    slug: str,
    bridge: ExternalContextBridge | None = None,
) -> Run:
    store.upsert_project(slug=PROJECT, github_repo="acme-org/atlas-service")
    started = interviews.start_interview(
        store,
        bridge or NullExternalContextBridge(),
        slug=slug,
        project_slug=PROJECT,
        title="Usage export",
        workflow="build-review-cold",
        initial_prompt="Export nightly usage reports.",
        source="mcp",
    )
    return started.state.run


def _answer_all(store: PostgresStore, slug: str, suffix: str = "") -> None:
    interviews.answer_interview(
        store,
        run_slug=slug,
        answers=[(slot, f"{slot} answer{suffix}") for slot in SPEC_SLOTS],
        question="What should the export do?",
        source="mcp",
        actor="operator",
    )


def _to_ratification(store: PostgresStore, slug: str) -> tuple[Run, Checkpoint]:
    run = _start(store, slug)
    _answer_all(store, slug)
    finished = interviews.finish_interview(store, run_slug=slug)
    return run, finished.checkpoint


def _decide(store: PostgresStore, cp_id: int, decision: str) -> tuple[Checkpoint, bool]:
    return control_plane.decide_checkpoint(
        store, checkpoint_id=cp_id, decision=decision, source="mcp"
    )


def _run(store: PostgresStore, run_id: int) -> Run:
    run = store.get_run_by_id(run_id)
    assert run is not None
    return run


# --- AC-2 / AC-4: grill approve and revise -----------------------------------------------------


def test_grill_approve_enqueues_one_job_and_replay_is_idempotent(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    dsn = migrated_db_urls["service"]
    run, cp = _to_ratification(store, "20261207-approve")
    assert (cp.kind, [o.option_key for o in cp.options]) == ("grill", ["approve", "revise"])
    assert _active_jobs(dsn, run.id) == 0

    decided, applied = _decide(store, cp.id, "approve")
    assert applied is True
    assert decided.decision_text == "approve"
    after = _run(store, run.id)
    assert (after.status, after.phase) == ("queued", "queued")
    assert _count(
        dsn,
        "select count(*) from bureau.worker_jobs where run_id = %s and status = 'pending'",
        (run.id,),
    ) == 1

    _, replay_applied = _decide(store, cp.id, "approve")
    assert replay_applied is False
    assert _active_jobs(dsn, run.id) == 1


def test_grill_revise_reopens_interview_and_second_finish_writes_v2(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    dsn = migrated_db_urls["service"]
    run, cp1 = _to_ratification(store, "20261207-revise")
    v1 = store.get_artifact(run.id, kind="spec", name="spec.md", version_no=1)
    assert v1 is not None
    v1_sha = v1.sha256

    _, applied = _decide(store, cp1.id, "revise")
    assert applied is True
    reopened = _run(store, run.id)
    assert (reopened.status, reopened.phase) == ("awaiting_human", "interview")
    assert _active_jobs(dsn, run.id) == 0

    interviews.answer_interview(
        store,
        run_slug=run.slug,
        answers=[("scope", "Only the billing tables.")],
        source="mcp",
        actor="operator",
    )
    finished = interviews.finish_interview(store, run_slug=run.slug)
    assert finished.spec.version_no == 2
    assert "Only the billing tables." in finished.spec.content_text
    assert finished.checkpoint.seq_no == 2
    assert finished.checkpoint.kind == "grill"
    assert finished.checkpoint.artifact_version_id == finished.spec.id
    assert "spec.md v2" in finished.checkpoint.question
    assert finished.run.phase == "spec_ratification"
    v1_again = store.get_artifact(run.id, kind="spec", name="spec.md", version_no=1)
    assert v1_again is not None
    assert v1_again.sha256 == v1_sha
    assert v1_sha == hashlib.sha256(v1_again.content_text.encode("utf-8")).hexdigest()
    assert _active_jobs(dsn, run.id) == 0

    _, approved = _decide(store, finished.checkpoint.id, "approve")
    assert approved is True
    assert _active_jobs(dsn, run.id) == 1


# --- AC-5: phase and input guards --------------------------------------------------------------


def test_answer_and_finish_refuse_the_wrong_phase(store: PostgresStore) -> None:
    run, cp = _to_ratification(store, "20261207-phases")

    with pytest.raises(WrongPhaseError):
        _answer_all(store, run.slug, " late")
    with pytest.raises(WrongPhaseError):
        interviews.finish_interview(store, run_slug=run.slug)

    _decide(store, cp.id, "approve")
    with pytest.raises(WrongPhaseError):
        _answer_all(store, run.slug, " after approval")
    with pytest.raises(WrongPhaseError):
        interviews.finish_interview(store, run_slug=run.slug)

    direct = control_plane.create_run(
        store,
        slug="20261207-direct",
        project_slug=PROJECT,
        title="Direct build",
        workflow="build-review-cold",
    )
    with pytest.raises(WrongPhaseError):
        _answer_all(store, direct.slug)
    with pytest.raises(WrongPhaseError):
        interviews.finish_interview(store, run_slug=direct.slug)
    assert store.list_run_decisions(direct.id) == []
    assert store.get_artifact(direct.id, kind="spec", name="spec.md") is None
    assert [c.kind for c in store.list_commands(direct.id)] == ["dispatch"]


def test_finish_with_a_missing_slot_is_spec_incomplete_and_writes_nothing(
    store: PostgresStore,
) -> None:
    run = _start(store, "20261207-incomplete")
    interviews.answer_interview(
        store,
        run_slug=run.slug,
        answers=[(slot, f"{slot} answer") for slot in SPEC_SLOTS[:-1]],
        source="mcp",
        actor="operator",
    )
    with pytest.raises(SpecIncompleteError):
        interviews.finish_interview(store, run_slug=run.slug)
    assert store.list_artifacts(run.id) == []
    assert store.list_checkpoints(run.id) == []
    assert _run(store, run.id).phase == "interview"


def test_grill_hold_and_multiline_title_are_invalid_request(store: PostgresStore) -> None:
    _, cp = _to_ratification(store, "20261207-hold")
    with pytest.raises(InvalidRequestError):
        _decide(store, cp.id, "hold")
    still = store.get_checkpoint(cp.id)
    assert still is not None
    assert still.status == "open"

    with pytest.raises(InvalidRequestError):
        interviews.start_interview(
            store,
            NullExternalContextBridge(),
            slug="20261207-two-lines",
            project_slug=PROJECT,
            title="Usage export\n# Injected",
        )
    assert store.get_run_by_slug("20261207-two-lines") is None


def test_answer_refuses_bad_slot_sets_before_writing(store: PostgresStore) -> None:
    run = _start(store, "20261207-bad-slots")
    bad_turns: list[list[tuple[str, str]]] = [
        [],
        [("outcome", "a"), ("outcome", "b")],
        [("deadline", "Friday")],
        [*[(slot, "x") for slot in SPEC_SLOTS], ("outcome", "y")],
    ]
    for answers in bad_turns:
        with pytest.raises(InvalidRequestError):
            interviews.answer_interview(
                store, run_slug=run.slug, answers=answers, source="mcp", actor="operator"
            )
    assert store.list_run_decisions(run.id) == []
    assert [c.kind for c in store.list_commands(run.id)] == ["dispatch"]


# --- AC-6 first half: steering tools on intake runs --------------------------------------------


def test_steering_tools_on_an_intake_run_enqueue_nothing(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    dsn = migrated_db_urls["service"]
    run = _start(store, "20261207-steer")
    control_plane.send_run_message(
        store, run_slug=run.slug, message="Keep the CSV columns stable.", source="mcp"
    )
    assert _active_jobs(dsn, run.id) == 0
    for action, value in (
        ("pause", ""),
        ("resume", ""),
        ("set_full_tilt", "true"),
        ("shift_workflow", "build-review-cold"),
    ):
        control_plane.update_run(
            store, run_slug=run.slug, action=action, source="mcp", value=value
        )
        assert _active_jobs(dsn, run.id) == 0, action
    after = _run(store, run.id)
    assert (after.status, after.phase) == ("awaiting_human", "interview")
    unprocessed = [c.kind for c in store.list_commands(run.id, unprocessed_only=True)]
    assert unprocessed == [
        "dispatch",
        "message",
        "pause",
        "resume",
        "set_full_tilt",
        "shift_workflow",
    ]


@pytest.mark.parametrize("stage", ["interview", "spec_ratification"])
def test_cancel_on_an_intake_run_is_one_store_write(
    store: PostgresStore, migrated_db_urls: dict[str, str], stage: str
) -> None:
    dsn = migrated_db_urls["service"]
    slug = f"20261207-cancel-{stage.replace('_', '-')}"
    if stage == "interview":
        run = _start(store, slug)
    else:
        run, _ = _to_ratification(store, slug)

    cancelled = control_plane.update_run(store, run_slug=slug, action="cancel", source="mcp")
    assert (cancelled.status, cancelled.phase) == ("cancelled", "cancelled")
    assert cancelled.closed_at is not None
    assert _active_jobs(dsn, run.id) == 0
    assert all(cp.status == "superseded" for cp in store.list_checkpoints(run.id))
    unprocessed = store.list_commands(run.id, unprocessed_only=True)
    assert [c.kind for c in unprocessed if c.kind == "cancel"] == []
    assert [c.kind for c in store.list_commands(run.id) if c.kind == "cancel"] == ["cancel"]


def test_cancel_on_a_run_create_run_takes_the_worker_path(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    dsn = migrated_db_urls["service"]
    store.upsert_project(slug=PROJECT, github_repo="acme-org/atlas-service")
    run = control_plane.create_run(
        store,
        slug="20261207-direct-cancel",
        project_slug=PROJECT,
        title="Direct build",
        workflow="build-review-cold",
    )
    result = control_plane.update_run(
        store, run_slug=run.slug, action="cancel", source="mcp"
    )
    assert (result.status, result.phase) == ("queued", "queued")
    cancels = [
        c for c in store.list_commands(run.id, unprocessed_only=True) if c.kind == "cancel"
    ]
    assert len(cancels) == 1
    assert _count(
        dsn,
        "select count(*) from bureau.worker_jobs where run_id = %s and status = 'pending'",
        (run.id,),
    ) == 1


# --- AC-5: approve after cancel ----------------------------------------------------------------


def test_approve_after_cancel_is_a_no_op(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    dsn = migrated_db_urls["service"]
    run, cp = _to_ratification(store, "20261207-approve-after-cancel")
    control_plane.update_run(store, run_slug=run.slug, action="cancel", source="mcp")

    for _ in range(2):  # the replay returns the same
        decided, applied = _decide(store, cp.id, "approve")
        assert applied is False
        assert decided.status == "superseded"
        assert _active_jobs(dsn, run.id) == 0
        kinds = [c.kind for c in store.list_commands(run.id)]
        assert "checkpoint_decide" not in kinds
        assert _run(store, run.id).status == "cancelled"

    with pytest.raises(InvalidRequestError):
        _decide(store, cp.id, "hold")


# --- AC-10(c): external context is returned, never stored --------------------------------------


def test_external_context_text_reaches_the_caller_and_no_table(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    bridge = _FakeBridge(f"Prior lesson: {CANARY}")
    store.upsert_project(slug=PROJECT, github_repo="acme-org/atlas-service")
    started = interviews.start_interview(
        store,
        bridge,
        slug="20261207-canary",
        project_slug=PROJECT,
        title="Usage export",
        initial_prompt="Export nightly usage reports.",
    )
    assert started.external_context_configured is True
    assert started.external_context is not None
    assert CANARY in started.external_context.text
    assert started.state.missing_slots == SPEC_SLOTS
    assert bridge.fetches == [
        {
            "project_slug": PROJECT,
            "github_repo": "acme-org/atlas-service",
            "title": "Usage export",
            "brief": "Export nightly usage reports.",
        }
    ]

    run = started.state.run
    _answer_all(store, run.slug)
    finished = interviews.finish_interview(store, run_slug=run.slug)
    _decide(store, finished.checkpoint.id, "approve")

    owner = migrated_db_urls["owner"]
    pattern = f"%{CANARY}%"
    assert _count(
        owner,
        "select count(*) from bureau.commands where run_id = %s"
        " and (body_text like %s or coalesce(raw_payload::text, '') like %s)",
        (run.id, pattern, pattern),
    ) == 0
    assert _count(
        owner,
        "select count(*) from bureau.run_decisions where run_id = %s"
        " and (decision_key like %s or decision_value like %s)",
        (run.id, pattern, pattern),
    ) == 0
    assert _count(
        owner,
        "select count(*) from bureau.artifact_versions where run_id = %s"
        " and content_text like %s",
        (run.id, pattern),
    ) == 0
    # The tables were written: the zero counts above are not over empty rows.
    assert _count(
        owner, "select count(*) from bureau.artifact_versions where run_id = %s", (run.id,)
    ) == 1


def test_unconfigured_bridge_is_not_called(store: PostgresStore) -> None:
    class _ExplodingBridge(_FakeBridge):
        @property
        def configured(self) -> bool:
            return False

    bridge = _ExplodingBridge("unused")
    store.upsert_project(slug=PROJECT, github_repo="acme-org/atlas-service")
    started = interviews.start_interview(
        store,
        bridge,
        slug="20261207-no-bridge",
        project_slug=PROJECT,
        title="Usage export",
    )
    assert started.external_context_configured is False
    assert started.external_context is None
    assert bridge.fetches == []
    assert [(c.kind, c.body_text) for c in store.list_commands(started.state.run.id)] == [
        ("dispatch", "Usage export")
    ]


def test_blank_decision_on_a_missing_checkpoint_is_invalid_request(store: PostgresStore) -> None:
    # The blank check runs before any store read, so the shipped error code does not change.
    with pytest.raises(InvalidRequestError):
        _decide(store, 987654, "   ")
