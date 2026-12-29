"""`bureau-lite` phase boundary on Postgres 17 with a real git worktree (run-local AC-7).

Each test builds a run branch with `GitWorktreeManager.create_worktree`, seeds scans and
verdicts through the store, then calls `BureauLiteDriver.close_phase` with a real `StepWorker`
as its host. Each test holds exactly one kind of gap. Prompt 05 adds the full-path tests.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from bureau.exceptions import BureauError
from bureau.models import FindingInput, Run, VerdictDecision
from bureau.providers.base import GuaranteedSpawnRunner, ProviderResult, SpawnSpec
from bureau.repositories.postgres import PostgresStore
from bureau.rules.risk_surfaces import parse_risk_tags, scan_commit
from bureau.worker.git_ops import GitWorktreeManager
from bureau.worker.github_delivery import LocalBareRepoDeliveryTransport
from bureau.worker.runner import StepWorker
from bureau.worker.workflows.bureau_lite import BOUNDARY_HEAD_MOVED, BureauLiteDriver

pytestmark = pytest.mark.postgres

GITHUB_REPO = "acme-org/atlas-service"
PROJECT_CONTEXT = (
    "# Project Context\n\n```json risk_tags\n"
    '{"tags": [{"id": "db-migrations", "level": "review", "paths": ["migrations/**"]}]}\n'
    "```\n"
)


class _NoSpawnProvider:
    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        raise AssertionError(f"no spawn expected, got {spec.role}")


def _git(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True)
    return out.stdout.decode("utf-8").strip()


def _init_bare_repo(tmp_path: Path) -> Path:
    bare = tmp_path / "origin" / "atlas-service.git"
    bare.parent.mkdir(parents=True)
    subprocess.run(
        ["git", "init", "--bare", "--initial-branch=main", str(bare)],
        check=True,
        capture_output=True,
    )
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", str(bare), str(seed)], check=True, capture_output=True)
    _git(seed, "config", "user.name", "Seed")
    _git(seed, "config", "user.email", "seed@example.invalid")
    (seed / "project-context.md").write_text(PROJECT_CONTEXT, encoding="utf-8")
    (seed / "README.md").write_text("atlas\n", encoding="utf-8")
    _git(seed, "add", ".")
    _git(seed, "commit", "-m", "chore: seed")
    _git(seed, "push", "origin", "HEAD:refs/heads/main")
    return bare


@dataclass
class _World:
    store: PostgresStore
    git: GitWorktreeManager
    driver: BureauLiteDriver
    run: Run
    worktree: Path
    start_sha: str

    def commit(self, rel: str, text: str) -> str:
        path = self.worktree / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        _git(self.worktree, "add", rel)
        _git(self.worktree, "commit", "-m", f"feat: {rel}")
        sha = _git(self.worktree, "rev-parse", "HEAD")
        self.run = self.store.update_run_state(self.run.id, head_sha=sha)
        return sha

    def scan(self, sha: str) -> bool:
        """Scan one commit as the driver's `risk_scan` does; return whether it is flagged."""
        assert self.run.base_sha is not None
        text = self.git.read_file_at(
            self.worktree, sha=self.run.base_sha, path="project-context.md", max_bytes=262_144
        )
        tags = parse_risk_tags(text) if text is not None else ()
        snap = self.git.capture_commit_diff(self.worktree, sha)
        risk = scan_commit(sha, snap.changed_paths, snap.diff_text, tags)
        self.store.record_commit_scan(
            run_id=self.run.id,
            commit_sha=sha,
            surfaces=risk.surfaces,
            risk_tags=risk.risk_tags,
        )
        return risk.flagged

    def seed_verdict(
        self,
        *,
        window_base: str,
        window_head: str,
        decision: VerdictDecision,
        findings: tuple[FindingInput, ...],
    ) -> None:
        art = self.store.save_artifact(
            run_id=self.run.id,
            kind="diff",
            name="unit.patch",
            content_text="diff --git a/migrations/0002_atlas.sql b/migrations/0002_atlas.sql\n",
            git_base_sha=window_base,
            git_head_sha=window_head,
        )
        spawn = self.store.start_spawn(
            run_id=self.run.id,
            role="cold_reviewer",
            host="claude",
            configured_model="model-alpha-7",
            actual_model="model-alpha-7",
            attempt_no=1,
            phase="unit_review",
        )
        self.store.finish_spawn(spawn.id, status="complete")
        self.store.record_verdict(
            run_id=self.run.id,
            spawn_id=spawn.id,
            review_mode="build_diff",
            decision=decision,
            findings=findings,
            artifact_version_id=art.id,
            git_head_sha=window_head,
            diff_sha="0" * 64,
        )


def _world(store: PostgresStore, tmp_path: Path) -> _World:
    bare = _init_bare_repo(tmp_path)
    git = GitWorktreeManager(
        mirrors_root=tmp_path / "mirrors",
        worktrees_root=tmp_path / "worktrees",
        repo_url_resolver={GITHUB_REPO: str(bare)},
    )
    project = store.upsert_project(slug="atlas-service", github_repo=GITHUB_REPO)
    run = store.create_run(
        slug="20261229-lite-boundary",
        project_id=project.id,
        title="Add atlas table",
        workflow="bureau-lite",
        enqueue=False,
    )
    prepared = git.create_worktree(
        github_repo=GITHUB_REPO, base_branch="main", run_slug=run.slug, issue_number=3
    )
    run = store.update_run_state(
        run.id,
        status="running",
        phase="phase_boundary",
        worktree_path=str(prepared.worktree_path),
        branch=prepared.branch,
        base_sha=prepared.base_sha,
        head_sha=prepared.head_sha,
        issue_number=3,
        pr_number=4,
    )
    stage_root = tmp_path / "stage"
    stage_root.mkdir()
    provider = _NoSpawnProvider()
    host = StepWorker(
        worker_id="worker-lite-e2e",
        store=store,
        provider=provider,
        git_manager=git,
        delivery=LocalBareRepoDeliveryTransport({GITHUB_REPO: bare}),
        stage_root=stage_root,
        lease_seconds=0,
    )
    driver = BureauLiteDriver(
        store, GuaranteedSpawnRunner(store, provider), git, stage_root, host
    )
    return _World(store, git, driver, run, prepared.worktree_path, prepared.head_sha)


def _assert_parked_at_boundary_fork(w: _World, gap_counts: str) -> None:
    parked = w.store.get_run_by_id(w.run.id)
    assert parked is not None
    assert (parked.status, parked.phase) == ("awaiting_human", "awaiting_boundary_adjudication")
    checkpoints = w.store.list_checkpoints(w.run.id)
    assert not any(cp.kind == "external_action" for cp in checkpoints)
    (fork,) = checkpoints
    assert fork.kind == "genuine_fork" and fork.status == "open"
    assert [o.option_key for o in fork.options] == ["retry", "cancel"]
    assert fork.signals == (1,)
    assert gap_counts in fork.question


BLOCKER = FindingInput(
    code="missing-index",
    severity="blocker",
    root_domain="code",
    anchor_path="migrations/0002_atlas.sql",
    anchor_quote="create table",
    summary="The new table has no index on its lookup column.",
)
WARNING = FindingInput(
    code="naming",
    severity="warning",
    root_domain="code",
    anchor_path="migrations/0002_atlas.sql",
    anchor_quote="create table",
    summary="Table name is singular.",
)


@pytest.mark.parametrize(
    "evidence",
    [
        "no_verdict",
        # Only the decision fails it: a BLOCKED verdict with no raised blocker.
        "blocked",
        # Only the raised blocker fails it: a passing decision with a raised blocker finding.
        "raised_blocker",
    ],
)
def test_unreviewed_flagged_commit_blocks_phase_closeout(
    store: PostgresStore, tmp_path: Path, evidence: str
) -> None:
    w = _world(store, tmp_path)
    flagged = w.commit("migrations/0002_atlas.sql", "create table atlas (id bigint);\n")
    # Every listed commit (the [skip ci] start commit too) has a scan: the only gap is review.
    assert w.git.list_commits(
        w.worktree, base_sha=w.run.base_sha or "", head_sha=flagged
    ) == (w.start_sha, flagged)
    assert w.scan(w.start_sha) is False
    assert w.scan(flagged) is True
    if evidence == "blocked":
        w.seed_verdict(
            window_base=w.start_sha, window_head=flagged, decision="BLOCKED", findings=(WARNING,)
        )
    elif evidence == "raised_blocker":
        w.seed_verdict(
            window_base=w.start_sha,
            window_head=flagged,
            decision="APPROVED_WITH_WARNINGS",
            findings=(BLOCKER,),
        )

    project = w.store.get_project_by_slug("atlas-service")
    assert project is not None
    report = w.driver.coverage_report(w.run, project)
    assert (report.unscanned, report.unreviewed) == ((), (flagged,))

    assert w.driver.close_phase(w.run, project) is False
    _assert_parked_at_boundary_fork(
        w,
        "0 unscanned commit(s) [none], 1 flagged commit(s) without a passing cold verdict"
        f" [{flagged[:8]}]",
    )


def test_unscanned_commit_blocks_phase_closeout(store: PostgresStore, tmp_path: Path) -> None:
    w = _world(store, tmp_path)
    unscanned = w.commit("docs/notes.md", "Notes.\n")
    # The start commit is scanned and nothing is flagged: the only gap is the missing scan.
    assert w.scan(w.start_sha) is False

    project = w.store.get_project_by_slug("atlas-service")
    assert project is not None
    report = w.driver.coverage_report(w.run, project)
    assert (report.unscanned, report.unreviewed) == ((unscanned,), ())

    assert w.driver.close_phase(w.run, project) is False
    _assert_parked_at_boundary_fork(
        w,
        f"1 unscanned commit(s) [{unscanned[:8]}], 0 flagged commit(s) without a passing"
        " cold verdict [none]",
    )
    assert [s.role for s in w.store.list_spawns(w.run.id)] == []


def test_flagged_commit_past_the_stored_head_fails_phase_closeout(
    store: PostgresStore, tmp_path: Path
) -> None:
    """A flagged, unscanned commit lands at the worktree HEAD (raw git, as a committing gate
    command would) while the store's head stays at the start commit. Coverage up to the stored
    head is complete, so only the live-HEAD check stops the boundary passing."""
    w = _world(store, tmp_path)
    assert w.scan(w.start_sha) is False
    (w.worktree / "migrations").mkdir()
    (w.worktree / "migrations" / "0002_atlas.sql").write_text(
        "create table atlas (id bigint);\n", encoding="utf-8"
    )
    _git(w.worktree, "add", "migrations/0002_atlas.sql")
    _git(w.worktree, "commit", "-m", "feat: atlas table")
    assert _git(w.worktree, "rev-parse", "HEAD") != w.run.head_sha == w.start_sha

    project = w.store.get_project_by_slug("atlas-service")
    assert project is not None
    with pytest.raises(BureauError) as caught:
        w.driver.close_phase(w.run, project)
    assert str(caught.value) == BOUNDARY_HEAD_MOVED
    assert w.store.list_checkpoints(w.run.id) == []
    assert not any(cp.kind == "external_action" for cp in w.store.list_checkpoints(w.run.id))
    assert [s.role for s in w.store.list_spawns(w.run.id)] == []
