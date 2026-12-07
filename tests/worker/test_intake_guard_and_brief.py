"""Worker intake park guard and brief / cold `task.md` composition (D-13, D-14; AC-6, AC-7; S-1).

Live Postgres plus a local bare Git origin. The coder stub records its prompt and fails, so each
flow stops right after the brief is handed over.
"""

from __future__ import annotations

from pathlib import Path

import psycopg
import pytest

from bureau.models import Run, TokenUsage
from bureau.providers.base import ProviderResult, SpawnSpec
from bureau.providers.external_context import NullExternalContextBridge
from bureau.repositories.postgres import PostgresStore
from bureau.rules.interview import SPEC_SLOTS, compose_cold_task_md
from bureau.services import control_plane, interviews
from bureau.worker.git_ops import GitWorktreeManager
from bureau.worker.github_delivery import LocalBareRepoDeliveryTransport
from bureau.worker.runner import StepWorker
from tests.api.test_mcp_and_e2e_build_review_cold import _init_bare_repo_with_seed_code

pytestmark = pytest.mark.postgres

GITHUB_REPO = "acme-org/atlas-service"
PROJECT = "atlas-service"
TURN_QUESTION = "Which reports matter most to finance?"
STEERING = "Keep the CSV columns stable."


class _RecordingFailingCoder:
    def __init__(self) -> None:
        self.calls: list[SpawnSpec] = []

    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        self.calls.append(spec)
        return ProviderResult(status="failed", output_text="", usage=TokenUsage(turns=1))


def _worker(
    store: PostgresStore, tmp_path: Path, provider: _RecordingFailingCoder
) -> StepWorker:
    bare_repo = _init_bare_repo_with_seed_code(tmp_path)
    return StepWorker(
        worker_id="worker-intake-1",
        store=store,
        provider=provider,
        git_manager=GitWorktreeManager(
            mirrors_root=tmp_path / "mirrors",
            worktrees_root=tmp_path / "worktrees",
            repo_url_resolver={GITHUB_REPO: str(bare_repo)},
        ),
        delivery=LocalBareRepoDeliveryTransport({GITHUB_REPO: bare_repo}),
        stage_root=tmp_path,
    )


def _jobs_by_status(dsn: str, run_id: int) -> dict[str, int]:
    with psycopg.connect(dsn) as conn:
        rows = conn.execute(
            "select status, count(*) from bureau.worker_jobs where run_id = %s group by status",
            (run_id,),
        ).fetchall()
    return {str(status): int(n) for status, n in rows}


def _ratified_run_slug(store: PostgresStore, slug: str, decision: str) -> str:
    store.upsert_project(slug=PROJECT, github_repo=GITHUB_REPO)
    started = interviews.start_interview(
        store,
        NullExternalContextBridge(),
        slug=slug,
        project_slug=PROJECT,
        title="Usage export",
        initial_prompt="Export nightly usage reports.",
    )
    control_plane.send_run_message(store, run_slug=slug, message=STEERING, source="mcp")
    interviews.answer_interview(
        store,
        run_slug=slug,
        answers=[(slot, f"The {slot} for the usage export.") for slot in SPEC_SLOTS],
        question=TURN_QUESTION,
        source="mcp",
        actor="operator",
    )
    finished = interviews.finish_interview(store, run_slug=slug)
    _, applied = control_plane.decide_checkpoint(
        store, checkpoint_id=finished.checkpoint.id, decision=decision, source="mcp"
    )
    assert applied is True
    return started.state.run.slug


def test_worker_parks_intake_job_without_requeue_loop(
    store: PostgresStore, migrated_db_urls: dict[str, str], tmp_path: Path
) -> None:
    dsn = migrated_db_urls["service"]
    provider = _RecordingFailingCoder()
    worker = _worker(store, tmp_path, provider)
    store.upsert_project(slug=PROJECT, github_repo=GITHUB_REPO)
    run = interviews.start_interview(
        store,
        NullExternalContextBridge(),
        slug="20261207-stray-job",
        project_slug=PROJECT,
        title="Usage export",
    ).state.run
    before = store.list_commands(run.id, unprocessed_only=True)
    assert [c.kind for c in before] == ["dispatch"]
    assert store.enqueue_job(run.id) is True

    assert worker.step_once() is True
    assert provider.calls == []
    after = store.get_run_by_id(run.id)
    assert after is not None
    assert (after.status, after.phase) == ("awaiting_human", "interview")
    assert store.list_commands(run.id, unprocessed_only=True) == before
    assert _jobs_by_status(dsn, run.id) == {"done": 1}
    assert worker.step_once() is False


class _ApproveDuringLeaseStore(PostgresStore):
    """Approves the grill right after the worker's first run read, while the stray job is leased.

    The worker therefore holds a stale intake read, and approval's own enqueue is a no-op on the
    partial unique index because the stray job is still leased.
    """

    checkpoint_id: int | None = None

    def get_run_by_id(self, run_id: int) -> Run | None:
        run = super().get_run_by_id(run_id)
        cp_id, self.checkpoint_id = self.checkpoint_id, None
        if cp_id is not None:
            _, applied = control_plane.decide_checkpoint(
                self, checkpoint_id=cp_id, decision="approve", source="mcp"
            )
            assert applied is True
        return run


def test_park_reenqueues_a_run_approved_while_its_stray_job_was_leased(
    migrated_db_urls: dict[str, str], tmp_path: Path
) -> None:
    dsn = migrated_db_urls["service"]
    racing = _ApproveDuringLeaseStore(dsn, min_size=1, max_size=6)
    try:
        provider = _RecordingFailingCoder()
        worker = _worker(racing, tmp_path, provider)
        racing.upsert_project(slug=PROJECT, github_repo=GITHUB_REPO)
        slug = "20261207-approve-race"
        run = interviews.start_interview(
            racing,
            NullExternalContextBridge(),
            slug=slug,
            project_slug=PROJECT,
            title="Usage export",
        ).state.run
        interviews.answer_interview(
            racing,
            run_slug=slug,
            answers=[(slot, f"The {slot} for the usage export.") for slot in SPEC_SLOTS],
            question=TURN_QUESTION,
            source="mcp",
            actor="operator",
        )
        finished = interviews.finish_interview(racing, run_slug=slug)
        racing.enqueue_job(run.id)
        assert _jobs_by_status(dsn, run.id) == {"pending": 1}

        racing.checkpoint_id = finished.checkpoint.id
        assert worker.step_once() is True
        assert racing.checkpoint_id is None
        assert provider.calls == []
        after = racing.get_run_by_id(run.id)
        assert after is not None
        assert (after.status, after.phase) == ("queued", "queued")
        assert _jobs_by_status(dsn, run.id) == {"done": 1, "pending": 1}
    finally:
        racing.close()


def test_approved_interview_brief_and_cold_task_md_carry_the_spec(
    store: PostgresStore, tmp_path: Path
) -> None:
    provider = _RecordingFailingCoder()
    worker = _worker(store, tmp_path, provider)
    slug = _ratified_run_slug(store, "20261207-brief", "approve")

    assert worker.step_once() is True
    assert len(provider.calls) == 1
    prompt = provider.calls[0].prompt
    run = store.get_run_by_slug(slug)
    assert run is not None
    spec = store.get_artifact(run.id, kind="spec", name="spec.md")
    assert spec is not None
    turn_bodies = [c.body_text for c in store.list_commands(run.id) if c.kind == "interview_turn"]
    assert len(turn_bodies) == 1

    assert "## Acceptance criteria\n\nThe acceptance_criteria for the usage export." in prompt
    assert spec.content_text.strip() in prompt
    assert STEERING in prompt
    assert TURN_QUESTION not in prompt
    assert all(body not in prompt for body in turn_bodies)

    cold = worker._cold_task_markdown(run)
    notes = ["Export nightly usage reports.", STEERING]
    assert cold == compose_cold_task_md(run.title, spec.content_text, notes)
    assert cold.startswith("# Spec: ")
    assert [line for line in cold.split("\n") if line.startswith("# ")] == [
        "# Spec: Usage export"
    ]
    assert TURN_QUESTION not in cold
    assert all(body not in cold for body in turn_bodies)


def test_upper_case_approve_stores_the_key_and_still_feeds_the_spec(
    store: PostgresStore, tmp_path: Path
) -> None:
    provider = _RecordingFailingCoder()
    worker = _worker(store, tmp_path, provider)
    slug = _ratified_run_slug(store, "20261207-upper-approve", "APPROVE")
    run = store.get_run_by_slug(slug)
    assert run is not None
    grills = [cp for cp in store.list_checkpoints(run.id) if cp.kind == "grill"]
    assert [cp.decision_text for cp in grills] == ["approve"]

    assert worker.step_once() is True
    assert len(provider.calls) == 1
    assert "## Acceptance criteria" in provider.calls[0].prompt


def test_run_create_brief_and_task_md_are_unchanged(
    store: PostgresStore, tmp_path: Path
) -> None:
    """S-1: a direct run's brief and cold task.md are today's text, byte for byte."""
    worker = _worker(store, tmp_path, _RecordingFailingCoder())
    store.upsert_project(slug=PROJECT, github_repo=GITHUB_REPO)
    run = control_plane.create_run(
        store,
        slug="20261207-direct-brief",
        project_slug=PROJECT,
        title="Widget",
        workflow="build-review-cold",
        initial_prompt="  \n Build the widget.  \n",
    )
    # Direct appends: send_run_message strips and refuses blanks, so it cannot store padding.
    store.append_command(
        run_id=run.id, source="mcp", kind="message", body_text="\tKeep it small. \n", enqueue=False
    )
    store.append_command(
        run_id=run.id, source="mcp", kind="message", body_text="   ", enqueue=False
    )

    commands = store.list_commands(run.id)
    pre_change = "\n\n".join(
        c.body_text.strip()
        for c in commands
        if c.kind in ("dispatch", "message") and c.body_text.strip()
    )
    assert pre_change == "Build the widget.\n\nKeep it small."

    brief = worker._latest_task_brief(run.id)
    assert brief == pre_change
    assert worker._cold_task_markdown(run) == f"# {run.title}\n\n{brief}\n"
    assert worker._cold_task_markdown(run) == "# Widget\n\nBuild the widget.\n\nKeep it small.\n"
