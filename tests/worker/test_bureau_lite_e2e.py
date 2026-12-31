"""`bureau-lite` on Postgres 17 with a real git worktree (run-local AC-6, AC-7, AC-8).

The boundary tests build a run branch with `GitWorktreeManager.create_worktree`, seed scans and
verdicts through the store, then call `BureauLiteDriver.close_phase` with a real `StepWorker` as
its host; each holds exactly one kind of gap. The full-path tests drive `StepWorker.step_once`
with a scripted provider and a local bare origin, from `queued` to the merge checkpoint and on
through the merge decision.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest

from bureau.exceptions import BureauError, GatePairingError
from bureau.models import (
    FindingInput,
    Project,
    ProjectGate,
    Run,
    TokenUsage,
    VerdictDecision,
)
from bureau.providers.base import GuaranteedSpawnRunner, ProviderResult, SpawnSpec
from bureau.repositories.postgres import PostgresStore
from bureau.rules.pairing import verify_gates_at_head
from bureau.rules.risk_surfaces import classify_risk_surfaces, parse_risk_tags, scan_commit
from bureau.worker import runner
from bureau.worker.git_ops import GateCommandResult, GitWorktreeManager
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
# The AC-6 seed: its one tag is the only thing that flags `src/atlas/reports/**`.
AC6_PROJECT_CONTEXT = (
    "# Project Context\n\n```json risk_tags\n"
    '{"tags": [{"id": "atlas-reports", "level": "review", "paths": ["src/atlas/reports/**"]}]}\n'
    "```\n"
)


class _NoSpawnProvider:
    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        raise AssertionError(f"no spawn expected, got {spec.role}")


# --- scripted coder commits --------------------------------------------------------------------

# One commit: path -> new file text. Every path and line here except the `migrations/` file
# misses every S1..S5 regex (`test_scripted_fixtures_are_unflagged_except_the_migration`).
Commit = Mapping[str, str]
# A coder pass that drives raw git in the worktree itself (merges, `commit-tree`, resets).
CoderAction = Callable[[Path], None]
NOTES: Commit = {"docs/notes.md": "Release notes for the atlas service.\n"}
LATER_NOTES: Commit = {"docs/later.md": "Follow-up notes.\n"}
# The AC-2 text, plus the `json risk_tags` block deleted from `project-context.md` in the same
# commit: a driver that read tags at HEAD would see none.
SUMMARY: Commit = {
    "src/atlas/reports/summary.py": "def total(rows):\n    return len(rows)\n",
    "project-context.md": "# Project Context\n",
}
MIGRATION: Commit = {"migrations/0002_atlas.sql": "create table atlas (id bigint);\n"}
MIGRATION_FIX: Commit = {
    "migrations/0002_atlas.sql": "create table atlas (id bigint primary key);\n"
}
BLOCKER_JSON = {
    "code": "missing-key",
    "severity": "blocker",
    "root_domain": "code",
    "anchor_path": "migrations/0002_atlas.sql",
    "anchor_quote": "create table",
    "summary": "The new table has no primary key.",
}


def _added_lines(files: Commit) -> str:
    return "".join(
        f"+{line}" for text in files.values() for line in text.splitlines(keepends=True)
    )


def test_scripted_fixtures_are_unflagged_except_the_migration() -> None:
    for files in (NOTES, LATER_NOTES, SUMMARY):
        assert classify_risk_surfaces(tuple(files), _added_lines(files)) == ()
    assert classify_risk_surfaces(tuple(MIGRATION), _added_lines(MIGRATION)) == ("S1",)
    # The AC-6 seed's own lines, which commit (b) removes, miss every regex too.
    assert classify_risk_surfaces(("project-context.md",), _added_lines(
        {"project-context.md": AC6_PROJECT_CONTEXT}
    )) == ()


class _ScriptedLiteProvider:
    """Each `mage` spawn pops one coder pass (a list of commits); each `cold_reviewer` spawn
    pops one decision. A spawn with nothing scripted for it fails the test."""

    def __init__(
        self, passes: Sequence[Sequence[Commit] | CoderAction], reviews: Sequence[str] = ()
    ) -> None:
        self.passes: list[list[Commit] | CoderAction] = [
            p if callable(p) else list(p) for p in passes
        ]
        self.reviews = list(reviews)
        self.patches: list[bytes] = []  # each staged `diff.patch`, as the reviewer read it

    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        if spec.role == "mage":
            assert self.passes, "no coder pass was expected here"
            scripted = self.passes.pop(0)
            if callable(scripted):
                scripted(spec.cwd)
                scripted = []
            for files in scripted:
                for rel, text in files.items():
                    path = spec.cwd / rel
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(text, encoding="utf-8")
                _git(spec.cwd, "add", "-A")
                _git(spec.cwd, "commit", "-m", f"feat: {', '.join(sorted(files))}")
            return ProviderResult(
                status="complete", output_text="coder step complete", usage=TokenUsage(turns=1)
            )
        if spec.role == "cold_reviewer":
            assert spec.isolated is True and spec.read_only is True
            assert self.reviews, "no cold review was expected here"
            decision = self.reviews.pop(0)
            self.patches.append((spec.cwd / "diff.patch").read_bytes())
            files = {
                name: hashlib.sha256((spec.cwd / name).read_bytes()).hexdigest()
                for name in ("diff.patch", "task.md")
            }
            payload = {
                "decision": decision,
                "diff_sha": files["diff.patch"],
                "artifacts_read": files,
                "findings": [BLOCKER_JSON] if decision == "BLOCKED" else [],
            }
            return ProviderResult(
                status="complete", output_text=json.dumps(payload), usage=TokenUsage(turns=1)
            )
        raise AssertionError(f"unexpected spawn {spec.role}")


class _RecordingDelivery(LocalBareRepoDeliveryTransport):
    def __init__(self, repos: Mapping[str, Path]) -> None:
        super().__init__(dict(repos))
        self.merge_calls: list[tuple[int, str, str]] = []

    def merge_pr(
        self, *, github_repo: str, pr_number: int, head_sha: str, merge_method: str = "merge"
    ) -> str:
        self.merge_calls.append((pr_number, head_sha, merge_method))
        return super().merge_pr(
            github_repo=github_repo,
            pr_number=pr_number,
            head_sha=head_sha,
            merge_method=merge_method,
        )


def _git(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True)
    return out.stdout.decode("utf-8").strip()


def _init_bare_repo(tmp_path: Path, context: str = PROJECT_CONTEXT) -> Path:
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
    (seed / "project-context.md").write_text(context, encoding="utf-8")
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
    worker: StepWorker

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
        risks = [
            scan_commit(sha, snap.changed_paths, snap.diff_text, tags)
            for snap in self.git.capture_commit_parent_diffs(self.worktree, sha)
        ]
        scan = self.store.record_commit_scan(
            run_id=self.run.id,
            commit_sha=sha,
            surfaces=tuple(dict.fromkeys(c for r in risks for c in r.surfaces)),
            risk_tags=tuple(dict.fromkeys(t for r in risks for t in r.risk_tags)),
        )
        return scan.flagged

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


def _world(
    store: PostgresStore,
    tmp_path: Path,
    provider: _ScriptedLiteProvider | None = None,
    context: str = PROJECT_CONTEXT,
) -> _World:
    bare = _init_bare_repo(tmp_path, context)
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
    spawner = provider or _NoSpawnProvider()
    host = StepWorker(
        worker_id="worker-lite-e2e",
        store=store,
        provider=spawner,
        git_manager=git,
        delivery=LocalBareRepoDeliveryTransport({GITHUB_REPO: bare}),
        stage_root=stage_root,
    )
    driver = BureauLiteDriver(
        store, GuaranteedSpawnRunner(store, spawner), git, stage_root, host
    )
    return _World(store, git, driver, run, prepared.worktree_path, prepared.head_sha, host)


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


# --- full path through `StepWorker.step_once` (AC-6, AC-7 (c), AC-8) ----------------------------


@dataclass
class _Full:
    store: PostgresStore
    git: GitWorktreeManager
    worker: StepWorker
    delivery: _RecordingDelivery
    project: Project
    run_id: int

    def run(self) -> Run:
        run = self.store.get_run_by_id(self.run_id)
        assert run is not None
        return run

    def count(self, role: str, phase: str | None = None) -> int:
        return sum(
            1
            for s in self.store.list_spawns(self.run_id)
            if s.role == role and (phase is None or s.phase == phase)
        )


def _full(
    store: PostgresStore,
    tmp_path: Path,
    provider: _ScriptedLiteProvider,
    base_history: Callable[[Path], None] | None = None,
) -> _Full:
    bare = _init_bare_repo(tmp_path, AC6_PROJECT_CONTEXT)
    if base_history is not None:
        # More commits on origin `main` before the run starts, made in the seed clone.
        base_history(tmp_path / "seed")
    git = GitWorktreeManager(
        mirrors_root=tmp_path / "mirrors",
        worktrees_root=tmp_path / "worktrees",
        repo_url_resolver={GITHUB_REPO: str(bare)},
    )
    delivery = _RecordingDelivery({GITHUB_REPO: bare})
    # No project gates: the local gate is `git diff --check` and the any-green rule applies.
    project = store.upsert_project(slug="atlas-service", github_repo=GITHUB_REPO)
    run = store.create_run(
        slug="20261229-lite-full",
        project_id=project.id,
        title="Add atlas reports",
        workflow="bureau-lite",
        initial_prompt="Add the atlas report summary.",
    )
    stage_root = tmp_path / "stage"
    stage_root.mkdir()
    worker = StepWorker(
        worker_id="worker-lite-full",
        store=store,
        provider=provider,
        git_manager=git,
        delivery=delivery,
        stage_root=stage_root,
    )
    return _Full(store, git, worker, delivery, project, run.id)


def _assert_lite_invariants(store: PostgresStore, git: GitWorktreeManager, run: Run) -> tuple[
    str, ...
]:
    """Every scenario: no `cold_reviewer` spawn outside `unit_review` (no full-diff review), no
    `conductor` spawn, a scan row for every commit in `base..HEAD`, and a parked merge
    checkpoint bound to the coder pass's `diff.patch` at HEAD. Returns `base..HEAD`."""
    assert run.worktree_path is not None and run.base_sha is not None
    assert run.head_sha is not None
    spawns = store.list_spawns(run.id)
    assert [s.phase for s in spawns if s.role == "cold_reviewer"] == [
        "unit_review" for s in spawns if s.role == "cold_reviewer"
    ]
    assert not any(s.role == "conductor" for s in spawns)
    commits = git.list_commits(
        Path(run.worktree_path), base_sha=run.base_sha, head_sha=run.head_sha
    )
    assert commits and commits[-1] == run.head_sha
    scanned = {s.commit_sha for s in store.list_commit_scans(run.id)}
    assert set(commits) <= scanned
    assert (run.status, run.phase) == ("awaiting_human", "awaiting_merge_approval")
    (merge_cp,) = [cp for cp in store.list_checkpoints(run.id) if cp.kind == "external_action"]
    assert merge_cp.status == "open"
    assert [o.option_key for o in merge_cp.options] == ["approve", "hold"]
    bound = store.get_artifact(run.id, kind="diff", name="diff.patch")
    assert bound is not None and merge_cp.artifact_version_id == bound.id
    assert bound.git_head_sha == run.head_sha
    return commits


def _park_at_merge(f: _Full) -> tuple[Run, tuple[str, ...]]:
    assert f.worker.step_once() is True
    assert f.worker.step_once() is False  # parked: no job left
    run = f.run()
    return run, _assert_lite_invariants(f.store, f.git, run)


def _merge_checkpoint_id(f: _Full) -> int:
    open_cps = f.store.list_checkpoints(f.run_id, open_only=True)
    (cp,) = [cp for cp in open_cps if cp.kind == "external_action"]
    return cp.id


def _record_terminal_checks(
    f: _Full, monkeypatch: pytest.MonkeyPatch
) -> list[BaseException | None]:
    """Wrap the worker's `bureau-lite` terminal check; record each outcome (None = passed)."""
    driver = f.worker._bureau_lite
    real: Callable[[Run, Project], None] = driver.terminal_check
    outcomes: list[BaseException | None] = []

    def recording(run: Run, project: Project) -> None:
        try:
            real(run, project)
        except BaseException as exc:
            outcomes.append(exc)
            raise
        outcomes.append(None)

    monkeypatch.setattr(driver, "terminal_check", recording)
    return outcomes


def _assert_unflagged_commit(f: _Full, run: Run, sha: str) -> None:
    """The commit's real captured paths and diff miss every S1..S5 regex."""
    snap = f.git.capture_commit_diff(Path(run.worktree_path or ""), sha)
    assert classify_risk_surfaces(snap.changed_paths, snap.diff_text) == ()


def test_only_flagged_window_is_cold_reviewed(store: PostgresStore, tmp_path: Path) -> None:
    """AC-6 (a): unflagged work only, so no cold review at all and no verdict anywhere."""
    f = _full(store, tmp_path, _ScriptedLiteProvider([[NOTES]]))
    run, commits = _park_at_merge(f)

    start, notes = commits
    _assert_unflagged_commit(f, run, notes)
    assert not any(s.flagged for s in store.list_commit_scans(run.id))
    assert f.count("cold_reviewer", "unit_review") == 0
    assert f.count("cold_reviewer") == 0
    assert f.count("mage") == 1
    assert store.list_verdicts(run.id) == []
    assert f.delivery.merge_calls == []


def test_base_project_context_tag_flags_commit(store: PostgresStore, tmp_path: Path) -> None:
    """AC-6 (b): the tag read at `base_sha` is the only flag; the same commit deletes the block."""
    f = _full(store, tmp_path, _ScriptedLiteProvider([[SUMMARY]], reviews=["APPROVED"]))
    run, commits = _park_at_merge(f)
    assert run.worktree_path is not None

    start, flagged = commits
    _assert_unflagged_commit(f, run, flagged)
    # HEAD carries no tag block, so only the read at `base_sha` can flag the commit.
    head_context = f.git.read_file_at(
        Path(run.worktree_path), sha=flagged, path="project-context.md", max_bytes=262_144
    )
    assert head_context == "# Project Context\n"
    (scan,) = [s for s in store.list_commit_scans(run.id) if s.commit_sha == flagged]
    assert (scan.surfaces, scan.risk_tags, scan.flagged) == ((), ("atlas-reports",), True)

    assert f.count("cold_reviewer", "unit_review") == 1
    assert f.count("mage") == 1
    (verdict,) = store.list_verdicts(run.id)
    assert (verdict.review_mode, verdict.decision) == ("build_diff", "APPROVED")
    assert verdict.git_head_sha == run.head_sha
    assert verdict.artifact_version_id is not None
    window = store.get_artifact_by_id(verdict.artifact_version_id)
    assert window is not None
    assert (window.kind, window.name, window.git_base_sha, window.git_head_sha) == (
        "diff",
        "unit.patch",
        start,
        run.head_sha,
    )


def test_blocked_window_rereviews_same_base(store: PostgresStore, tmp_path: Path) -> None:
    """AC-6 (c): an S1 window BLOCKED, a fix commit, then the same base reviewed to new HEAD."""
    f = _full(
        store,
        tmp_path,
        _ScriptedLiteProvider([[MIGRATION], [MIGRATION_FIX]], reviews=["BLOCKED", "APPROVED"]),
    )
    run, commits = _park_at_merge(f)

    start, first, fix = commits
    assert fix == run.head_sha
    assert f.count("cold_reviewer", "unit_review") == 2
    assert f.count("mage") == 2
    blocked, approved = store.list_verdicts(run.id)
    assert (blocked.decision, approved.decision) == ("BLOCKED", "APPROVED")
    windows = []
    for verdict in (blocked, approved):
        assert verdict.artifact_version_id is not None
        art = store.get_artifact_by_id(verdict.artifact_version_id)
        assert art is not None and art.name == "unit.patch"
        windows.append((art.git_base_sha, art.git_head_sha))
    assert windows == [(start, first), (start, fix)]


# `pay.py` is flagged by its S2 lines only; a later commit in the same pass hides `.py` diffs
# behind HEAD's `.gitattributes`, `logo.bin` holds a NUL that Postgres text cannot store, and
# `notes.txt` a mid-line CR that the staged patch, the artifact and `diff_sha` must all keep.
PAY: Commit = {
    "pay.py": "import stripe\n\nstripe.charge(amount)\n",
    "logo.bin": "\x89PNG\x00\x01\n",
    "notes.txt": "one\rtwo\n",
}
HIDE_PY: Commit = {".gitattributes": "*.py -diff\n"}


def test_window_is_reviewed_as_text_whatever_head_attributes_say(
    store: PostgresStore, tmp_path: Path
) -> None:
    """The cold reviewer and the saved `unit.patch` both hold `pay.py`'s added lines as text,
    not the base85 binary patch HEAD's `*.py -diff` gives an attribute-honouring diff."""
    provider = _ScriptedLiteProvider([[PAY, HIDE_PY]], reviews=["APPROVED"])
    f = _full(store, tmp_path, provider)
    run, commits = _park_at_merge(f)

    start, pay, hide = commits
    flagged = {s.commit_sha for s in store.list_commit_scans(run.id) if s.flagged}
    assert flagged == {pay}
    (staged,) = provider.patches
    text = staged.decode("utf-8")
    assert "+import stripe\n" in text and "+stripe.charge(amount)\n" in text
    assert "GIT binary patch" not in text
    assert "+one\rtwo\n" in text
    (verdict,) = store.list_verdicts(run.id)
    assert verdict.decision == "APPROVED" and verdict.artifact_version_id is not None
    window = store.get_artifact_by_id(verdict.artifact_version_id)
    assert window is not None and window.name == "unit.patch"
    assert (window.git_base_sha, window.git_head_sha) == (start, hide)
    assert window.content_text.encode("utf-8") == staged
    assert verdict.diff_sha == hashlib.sha256(staged).hexdigest()


@pytest.mark.parametrize("decision", ["retry", "cancel"])
def test_boundary_retry_rescans_and_passes(
    store: PostgresStore, tmp_path: Path, decision: str
) -> None:
    """AC-7 (c) through `step_once`. The gap is seeded as in the boundary tests above: a flagged
    commit with no scan row. `retry` resumes at `risk_scan` (no coder spawn), scans and reviews
    it, and the boundary passes to the merge checkpoint; `cancel` closes the run."""
    provider = _ScriptedLiteProvider([], reviews=["APPROVED"] if decision == "retry" else [])
    w = _world(store, tmp_path, provider, context=AC6_PROJECT_CONTEXT)
    flagged = w.commit("migrations/0002_atlas.sql", "create table atlas (id bigint);\n")
    assert w.scan(w.start_sha) is False
    assert w.run.base_sha is not None
    # As the coder pass leaves it: the merge checkpoint binds this artifact.
    store.save_artifact(
        run_id=w.run.id,
        kind="diff",
        name="diff.patch",
        content_text="diff --git a/migrations/0002_atlas.sql b/migrations/0002_atlas.sql\n",
        git_base_sha=w.run.base_sha,
        git_head_sha=flagged,
    )
    store.enqueue_job(w.run.id)
    assert w.worker.step_once() is True

    parked = store.get_run_by_id(w.run.id)
    assert parked is not None
    assert (parked.status, parked.phase) == ("awaiting_human", "awaiting_boundary_adjudication")
    (fork,) = store.list_checkpoints(w.run.id)
    assert fork.kind == "genuine_fork" and f"1 unscanned commit(s) [{flagged[:8]}]" in fork.question

    store.decide_checkpoint(fork.id, decision_text=decision, source="mcp")
    assert w.worker.step_once() is True
    assert w.worker.step_once() is False
    done = store.get_run_by_id(w.run.id)
    assert done is not None

    if decision == "cancel":
        assert (done.status, done.phase, done.worktree_path) == ("cancelled", "cancelled", None)
        assert not w.worktree.exists()
        assert store.list_spawns(w.run.id) == []
        assert not any(cp.kind == "external_action" for cp in store.list_checkpoints(w.run.id))
        return

    _assert_lite_invariants(store, w.git, done)
    assert done.head_sha == flagged
    (scan,) = [s for s in store.list_commit_scans(w.run.id) if s.commit_sha == flagged]
    assert scan.surfaces == ("S1",)
    # No coder spawn: one unit review over `(start, flagged]`, then the gates and the boundary.
    assert [(s.role, s.phase) for s in store.list_spawns(w.run.id)] == [
        ("cold_reviewer", "unit_review")
    ]
    (verdict,) = store.list_verdicts(w.run.id)
    assert verdict.decision == "APPROVED" and verdict.artifact_version_id is not None
    window = store.get_artifact_by_id(verdict.artifact_version_id)
    assert window is not None
    assert (window.name, window.git_base_sha, window.git_head_sha) == (
        "unit.patch",
        w.start_sha,
        flagged,
    )


def test_merge_rechecks_coverage(
    store: PostgresStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-8: after the merge checkpoint opens, with HEAD unchanged, a later BLOCKED verdict over
    `(S, F]` leaves the flagged commit unreviewed; the gates at HEAD stay green, so only the
    coverage re-check can refuse the approved merge."""
    f = _full(
        store, tmp_path, _ScriptedLiteProvider([[MIGRATION, NOTES]], reviews=["APPROVED"])
    )
    run, commits = _park_at_merge(f)
    assert run.head_sha is not None

    start, flagged, head = commits
    assert head == run.head_sha
    _assert_unflagged_commit(f, run, head)
    (approved,) = store.list_verdicts(run.id)
    assert approved.artifact_version_id is not None
    first_window = store.get_artifact_by_id(approved.artifact_version_id)
    assert first_window is not None
    assert (first_window.git_base_sha, first_window.git_head_sha) == (start, head)
    assert f.count("cold_reviewer", "unit_review") == 1 and f.count("mage") == 1

    # The run's own unit-review spawn: no new spawn row.
    (review_spawn,) = [s for s in store.list_spawns(run.id) if s.role == "cold_reviewer"]
    narrow = store.save_artifact(
        run_id=run.id,
        kind="diff",
        name="unit.patch",
        content_text="diff --git a/migrations/0002_atlas.sql b/migrations/0002_atlas.sql\n",
        git_base_sha=start,
        git_head_sha=flagged,
    )
    blocked = store.record_verdict(
        run_id=run.id,
        spawn_id=review_spawn.id,
        review_mode="build_diff",
        decision="BLOCKED",
        artifact_version_id=narrow.id,
        git_head_sha=flagged,
    )
    assert blocked.id > approved.id
    # Gates at HEAD are green: `verify_gates_at_head` alone would let the merge through.
    verify_gates_at_head(
        head_sha=head,
        required_gate_names=[],
        gate_runs=store.list_gate_runs(run.id, head_sha=head),
    )

    outcomes = _record_terminal_checks(f, monkeypatch)
    store.decide_checkpoint(_merge_checkpoint_id(f), decision_text="approve", source="mcp")
    assert f.worker.step_once() is True

    (outcome,) = outcomes
    assert isinstance(outcome, GatePairingError)
    assert str(outcome).startswith("phase coverage incomplete: 0 unscanned commit(s)")
    assert f"1 flagged commit(s) without a passing cold verdict [{flagged[:8]}]" in str(outcome)
    failed = f.run()
    assert (failed.status, failed.phase) == ("failed", "failed")
    assert f.delivery.merge_calls == []
    assert f.count("cold_reviewer") == f.count("cold_reviewer", "unit_review") == 1
    assert not any(s.role == "conductor" for s in store.list_spawns(run.id))


def test_happy_path_merges_once(
    store: PostgresStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-8, no drift: scenario (a) (no verdict anywhere) merges once with a merge commit."""
    f = _full(store, tmp_path, _ScriptedLiteProvider([[NOTES]]))
    run, commits = _park_at_merge(f)
    assert run.worktree_path is not None
    assert store.list_verdicts(run.id) == []

    outcomes = _record_terminal_checks(f, monkeypatch)
    store.decide_checkpoint(_merge_checkpoint_id(f), decision_text="approve", source="mcp")
    assert f.worker.step_once() is True
    assert f.worker.step_once() is False

    assert outcomes == [None]
    assert f.delivery.merge_calls == [(run.pr_number, run.head_sha, "merge")]
    done = f.run()
    assert (done.status, done.phase, done.worktree_path) == ("complete", "complete", None)
    assert not Path(run.worktree_path).exists()
    assert f.count("conductor") == 0
    assert f.count("cold_reviewer") == 0 and f.count("mage") == 1
    assert {s.commit_sha for s in store.list_commit_scans(run.id)} >= set(commits)


def test_head_drift_after_park_refuses_merge_before_the_terminal_check(
    store: PostgresStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The merge handler's HEAD-drift guard runs ahead of the coverage re-check: a commit made
    in the worktree after the park fails the approved merge before `terminal_check` runs."""
    f = _full(store, tmp_path, _ScriptedLiteProvider([[NOTES]]))
    run, _commits = _park_at_merge(f)
    assert run.worktree_path is not None
    worktree = Path(run.worktree_path)
    (worktree / "docs" / "later.md").write_text(LATER_NOTES["docs/later.md"], encoding="utf-8")
    _git(worktree, "add", "-A")
    _git(worktree, "commit", "-m", "feat: later notes")
    assert _git(worktree, "rev-parse", "HEAD") != run.head_sha

    outcomes = _record_terminal_checks(f, monkeypatch)
    store.decide_checkpoint(_merge_checkpoint_id(f), decision_text="approve", source="mcp")
    assert f.worker.step_once() is True

    assert outcomes == []
    assert f.delivery.merge_calls == []
    failed = f.run()
    assert (failed.status, failed.phase) == ("failed", "failed")


# --- merges in `base..HEAD` (Envoy review 2, B3) ------------------------------------------------

REPORT_PATH = "src/report.py"  # misses every S1..S5 path rule and the AC-6 tag
REPORT_SOURCE = "import stripe\n\nstripe.charge(amount)\n"


def _add_then_remove_report(seed: Path) -> None:
    """Base history: `c0` adds the payment code on an unflagged path, `c1` (the new `main`
    tip, so the run's `base_sha`) removes it."""
    (seed / "src").mkdir()
    (seed / REPORT_PATH).write_text(REPORT_SOURCE, encoding="utf-8")
    _git(seed, "add", "-A")
    _git(seed, "commit", "-m", "feat: report")
    _git(seed, "rm", "-q", REPORT_PATH)
    _git(seed, "commit", "-m", "revert: report")
    _git(seed, "push", "origin", "HEAD:refs/heads/main")


def _merge_old_base_tree(worktree: Path) -> None:
    """The Envoy's coder: `M = commit-tree c0^{tree} -p c0 -p c1`, then HEAD at `M`."""
    c1 = _git(worktree, "rev-parse", "refs/remotes/origin/main")
    c0 = _git(worktree, "rev-parse", f"{c1}^1")
    merge = _git(worktree, "commit-tree", f"{c0}^{{tree}}", "-p", c0, "-p", c1, "-m", "merge")
    _git(worktree, "reset", "-q", "--hard", merge)


def test_merge_with_an_old_base_ancestor_parent_fails_the_run(
    store: PostgresStore, tmp_path: Path
) -> None:
    """`rev-list base..M` lists only `M` and `diff M^1 M` is empty, while `M`'s tree re-adds
    the payment code base removed. The run fails at the scan with fixed text: no scan row, no
    review, no merge checkpoint, no merge. (A review is scripted, so a driver that let `M`
    through to its window would reach the merge checkpoint instead.)"""
    provider = _ScriptedLiteProvider([_merge_old_base_tree], reviews=["APPROVED"])
    f = _full(store, tmp_path, provider, base_history=_add_then_remove_report)

    assert f.worker.step_once() is True
    run = f.run()
    assert (run.status, run.phase) == ("failed", "failed")
    assert run.worktree_path is not None and run.base_sha is not None
    worktree = Path(run.worktree_path)
    head = _git(worktree, "rev-parse", "HEAD")
    c1 = run.base_sha
    c0 = _git(worktree, "rev-parse", f"{c1}^1")
    # The premise, as the Envoy found it.
    assert _git(worktree, "rev-list", f"{c1}..{head}") == head
    assert _git(worktree, "rev-parse", f"{head}^1", f"{head}^2").split() == [c0, c1]
    assert _git(worktree, "diff", f"{head}^1", head) == ""
    assert "+stripe.charge(amount)" in _git(worktree, "diff", c1, head)
    assert f.git.list_commit_parents(worktree, base_sha=c1, head_sha=head) == (
        (head, (c0, c1)),
    )

    assert store.list_commit_scans(run.id) == []
    assert f.count("cold_reviewer") == 0 and f.count("mage") == 1
    assert store.list_verdicts(run.id) == []
    assert not any(cp.kind == "external_action" for cp in store.list_checkpoints(run.id))
    assert f.delivery.merge_calls == []
    assert provider.reviews == ["APPROVED"]


def _merge_pay_and_notes(worktree: Path) -> None:
    """Two listed commits and their merge: `pay` (S2) on the first-parent side and `notes`
    on the second. `diff M^1 M` brings in only the notes; the S2 lines show against `M^2`."""
    branch = _git(worktree, "rev-parse", "--abbrev-ref", "HEAD")
    start = _git(worktree, "rev-parse", "HEAD")
    _git(worktree, "switch", "-q", "-c", "side", start)
    (worktree / "docs").mkdir(exist_ok=True)
    (worktree / "docs" / "notes.md").write_text(NOTES["docs/notes.md"], encoding="utf-8")
    _git(worktree, "add", "-A")
    _git(worktree, "commit", "-q", "-m", "docs: notes")
    _git(worktree, "switch", "-q", branch)
    (worktree / "src").mkdir(exist_ok=True)
    (worktree / REPORT_PATH).write_text(REPORT_SOURCE, encoding="utf-8")
    _git(worktree, "add", "-A")
    _git(worktree, "commit", "-q", "-m", "feat: report")
    _git(worktree, "merge", "-q", "--no-ff", "--no-edit", "side")


def test_merge_of_listed_commits_is_scanned_against_every_parent(
    store: PostgresStore, tmp_path: Path
) -> None:
    provider = _ScriptedLiteProvider([_merge_pay_and_notes], reviews=["APPROVED"])
    f = _full(store, tmp_path, provider)
    run, commits = _park_at_merge(f)
    assert run.worktree_path is not None and run.head_sha is not None
    worktree = Path(run.worktree_path)
    merge = run.head_sha
    pay, notes = _git(worktree, "rev-parse", f"{merge}^1", f"{merge}^2").split()
    assert set(commits) == {commits[0], pay, notes, merge}
    # Against its first parent alone the merge is unflagged.
    _assert_unflagged_commit(f, run, merge)

    rows = {s.commit_sha: s for s in store.list_commit_scans(run.id)}
    assert rows[merge].surfaces == ("S2",) and rows[merge].flagged
    assert rows[pay].surfaces == ("S2",)
    assert not rows[notes].flagged
    assert f.count("cold_reviewer", "unit_review") == 1


# --- the lease between gate rows (Envoy review 2, W-a) ------------------------------------------


@pytest.mark.parametrize(
    "gates",
    [(), (ProjectGate(name="lint", command="true"), ProjectGate(name="unit", command="true"))],
)
def test_lease_lost_during_a_gate_records_no_gate_run(
    store: PostgresStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    gates: tuple[ProjectGate, ...],
) -> None:
    """The lease is lost while the first gate command runs: no gate row lands at HEAD (a stale
    worker's late green there could outvote a newer red), and nothing past the gates runs."""
    provider = _ScriptedLiteProvider([[NOTES]])
    f = _full(store, tmp_path, provider)
    store.upsert_project(slug="atlas-service", github_repo=GITHUB_REPO, gates=gates)
    sandbox = f.worker._sandbox
    real_run_gate = sandbox.run_gate
    gate_calls: list[str] = []

    def run_gate_then_lose_the_lease(worktree: Path, command: str) -> GateCommandResult:
        result = real_run_gate(worktree, command)
        gate_calls.append(command)
        heartbeat = f.worker._active_heartbeat  # the step's own lease heartbeat
        assert isinstance(heartbeat, runner._LeaseHeartbeat)
        heartbeat._lost.set()
        return result

    monkeypatch.setattr(sandbox, "run_gate", run_gate_then_lose_the_lease)
    assert f.worker.step_once() is True

    assert len(gate_calls) == 1
    assert store.list_gate_runs(f.run_id) == []
    run = f.run()
    assert (run.status, run.phase) == ("running", "phase_gates")
    assert store.list_checkpoints(f.run_id) == [] and f.delivery.merge_calls == []
    assert f.worker._active_heartbeat is None
