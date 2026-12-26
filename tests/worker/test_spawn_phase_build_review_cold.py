"""A build-review-cold run records each spawn's worker phase (run-local AC-13)."""

from __future__ import annotations

from pathlib import Path

import pytest

from bureau.models import ProjectGate
from bureau.repositories.postgres import PostgresStore
from bureau.worker.git_ops import GitWorktreeManager
from bureau.worker.github_delivery import LocalBareRepoDeliveryTransport
from bureau.worker.runner import StepWorker
from tests.api.test_mcp_and_e2e_build_review_cold import (
    _init_bare_repo_with_seed_code,
    _ScriptedBuildAndColdReviewProvider,
)

pytestmark = pytest.mark.postgres


def test_build_review_cold_spawns_carry_coding_and_cold_review_phases(
    store: PostgresStore,
    tmp_path: Path,
) -> None:
    bare_repo = _init_bare_repo_with_seed_code(tmp_path)
    github_repo = "acme-org/atlas-service"
    project = store.upsert_project(
        slug="atlas-service",
        github_repo=github_repo,
        gates=[ProjectGate(name="unittest", command="python3 -m unittest")],
    )
    run = store.create_run(
        slug="20261226-spawn-phase-e2e",
        project_id=project.id,
        title="Add multiply helper and unit test",
        workflow="build-review-cold",
        initial_prompt="Add multiply(a, b) to calc.py with unit test coverage.",
    )

    stage_root = tmp_path / "cold_stage"
    stage_root.mkdir()
    worker = StepWorker(
        worker_id="worker-spawn-phase",
        store=store,
        provider=_ScriptedBuildAndColdReviewProvider(),
        git_manager=GitWorktreeManager(
            mirrors_root=tmp_path / "mirrors",
            worktrees_root=tmp_path / "worktrees",
            repo_url_resolver={github_repo: str(bare_repo)},
        ),
        delivery=LocalBareRepoDeliveryTransport({github_repo: bare_repo}),
        stage_root=stage_root,
    )
    assert worker.step_once() is True

    parked = store.get_run_by_id(run.id)
    assert parked is not None
    assert parked.phase == "awaiting_merge_approval"

    spawns = store.list_spawns(run.id)
    # Round 1 fails the unittest gate and bounces; round 2 passes and goes to cold review.
    assert [(s.role, s.attempt_no, s.phase) for s in spawns] == [
        ("mage", 1, "coding"),
        ("mage", 2, "coding"),
        ("cold_reviewer", 1, "cold_review"),
    ]
    assert all(s.status == "complete" for s in spawns)
