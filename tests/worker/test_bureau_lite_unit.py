"""`BureauLiteDriver` against a stub store, git and host (run-local AC-5, AC-7, AC-19).

No database and no real CLI. The cold reviewer goes through the real `GuaranteedSpawnRunner`,
stager and verdict parser, backed by a scripted provider that fails the test when a review is
not expected. Coder passes are the stub host's: each appends scripted commits to the stub git.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest

from bureau.exceptions import BureauError, GatePairingError, InvalidRequestError
from bureau.models import (
    ArtifactKind,
    ArtifactVersion,
    Checkpoint,
    CheckpointKind,
    CheckpointOption,
    CommitScan,
    FindingInput,
    FindingRecord,
    GateRun,
    Project,
    ProjectGate,
    ReviewMode,
    RolePolicyConfig,
    RoutingPolicySnapshot,
    Run,
    RunStatus,
    SpawnRecord,
    SpawnStatus,
    SurfaceCode,
    TokenUsage,
    VerdictDecision,
    VerdictRecord,
)
from bureau.providers.base import GuaranteedSpawnRunner, ProviderResult, SpawnSpec
from bureau.repositories.protocols import Store
from bureau.rules.coverage import OUTSIDE_PARENT_REFUSAL
from bureau.worker import runner
from bureau.worker.git_ops import DiffSnapshot, GitOperationError, GitWorktreeManager
from bureau.worker.workflows import bureau_lite
from bureau.worker.workflows.build_steps import BuildHost
from bureau.worker.workflows.bureau_lite import (
    BOUNDARY_HEAD_MOVED,
    UNKNOWN_PHASE,
    BureauLiteDriver,
)
from bureau.worker.workflows.planning import Heartbeat

NOW = datetime(2026, 12, 29, tzinfo=UTC)
BASE = "b" * 40
TIP = "f" * 40
TAGS = (
    "# Project\n\n```json risk_tags\n"
    '{"tags": [{"id": "atlas-reports", "level": "review", "paths": ["src/atlas/reports/**"]}]}\n'
    "```\n"
)
MALFORMED_TAGS = "```json risk_tags\n{\"tags\": [{\"id\": \"x\"}]}\n```\n"
FINDING = {
    "code": "missing-index",
    "severity": "blocker",
    "root_domain": "code",
    "anchor_path": "migrations/0002_atlas.sql",
    "anchor_quote": "create table",
    "summary": "FINDING-SUMMARY-TEXT",
}
PROJECT = Project(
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


def _sha(n: int) -> str:
    return f"{n:040d}"


def _run(phase: str, **overrides: Any) -> Run:
    base = Run(
        id=7,
        slug="20261229-lite",
        project_id=1,
        project_slug="atlas-service",
        campaign_id=None,
        title="Add report summary",
        workflow="bureau-lite",
        status="running",
        phase=phase,
        runtime="claude",
        full_tilt=False,
        worktree_path="/nonexistent/worktree",
        branch="feat/3-20261229-lite",
        base_sha=BASE,
        head_sha=BASE,
        issue_number=3,
        pr_number=4,
        created_at=NOW,
        updated_at=NOW,
        closed_at=None,
    )
    return replace(base, **overrides)


@dataclass(frozen=True)
class _Commit:
    sha: str
    paths: tuple[str, ...]
    diff_text: str


class _StubGit:
    """Linear history after `BASE`. Tags differ at `BASE` and at any other SHA, so a read at
    the wrong commit shows."""

    def __init__(self) -> None:
        self.commits: list[_Commit] = []
        self.tags_at_base: str | None = TAGS
        self.tags_elsewhere: str | None = None
        self.tip_text: str | None = TAGS
        self.unresolvable: set[tuple[str, str]] = set()
        self.window_bases: list[str] = []
        self.tip_reads = 0
        self.tag_read_shas: list[str] = []
        # Parents other than the linear default, and per-(commit, parent) side diffs.
        self.parents: dict[str, tuple[str, ...]] = {}
        self.side_diffs: dict[tuple[str, str], tuple[str, tuple[str, ...]]] = {}

    def head(self) -> str:
        return self.commits[-1].sha if self.commits else BASE

    def read_head_sha(self, worktree_path: Path) -> str:
        return self.head()

    def add(self, *paths: str) -> str:
        sha = _sha(len(self.commits) + 1)
        diff = "".join(f"diff --git a/{p} b/{p}\n+line\n" for p in paths)
        self.commits.append(_Commit(sha, tuple(paths), diff))
        return sha

    def _index(self, sha: str) -> int:
        if sha == BASE:
            return 0
        for i, c in enumerate(self.commits):
            if c.sha == sha:
                return i + 1
        raise GitOperationError("git rev-list failed: unknown revision")

    def list_commits(self, worktree: Path, *, base_sha: str, head_sha: str) -> tuple[str, ...]:
        if (base_sha, head_sha) in self.unresolvable:
            raise GitOperationError("git rev-list failed: bad object")
        lo, hi = self._index(base_sha), self._index(head_sha)
        return tuple(c.sha for c in self.commits[lo:hi])

    def _parents(self, sha: str) -> tuple[str, ...]:
        if sha in self.parents:
            return self.parents[sha]
        idx = self._index(sha)
        return (BASE if idx == 1 else self.commits[idx - 2].sha,)

    def list_commit_parents(
        self, worktree: Path, *, base_sha: str, head_sha: str
    ) -> tuple[tuple[str, tuple[str, ...]], ...]:
        return tuple(
            (sha, self._parents(sha))
            for sha in self.list_commits(worktree, base_sha=base_sha, head_sha=head_sha)
        )

    def capture_commit_parent_diffs(
        self, worktree: Path, commit_sha: str
    ) -> tuple[DiffSnapshot, ...]:
        """One snapshot per parent; `side_diffs` adds text seen only against a later parent."""
        commit = self.commits[self._index(commit_sha) - 1]
        parents = self._parents(commit_sha)
        snaps = [DiffSnapshot(parents[0], commit.sha, commit.diff_text, "0" * 64, commit.paths)]
        for parent in parents[1:]:
            text, paths = self.side_diffs.get((commit_sha, parent), ("", ()))
            snaps.append(DiffSnapshot(parent, commit.sha, text, "0" * 64, paths))
        return tuple(snaps)

    def capture_commit_diff(self, worktree: Path, commit_sha: str) -> DiffSnapshot:
        raise AssertionError("bureau-lite scans every parent with capture_commit_parent_diffs")

    def capture_diff(self, worktree_path: Path, *, base_sha: str) -> DiffSnapshot:
        raise AssertionError("bureau-lite reads its window with capture_range_diff")

    def capture_range_diff(self, worktree: Path, *, base_sha: str, head_sha: str) -> DiffSnapshot:
        self.window_bases.append(base_sha)
        lo, hi = self._index(base_sha), self._index(head_sha)
        text = "".join(c.diff_text for c in self.commits[lo:hi]) or "diff --git a/x b/x\n"
        paths = tuple(p for c in self.commits[lo:hi] for p in c.paths)
        return DiffSnapshot(base_sha, head_sha, text, "0" * 64, paths)

    def read_file_at(self, repo_path: Path, *, sha: str, path: str, max_bytes: int) -> str | None:
        assert path == "project-context.md"
        self.tag_read_shas.append(sha)
        return self.tags_at_base if sha == BASE else self.tags_elsewhere

    def read_base_tip_file(
        self, *, github_repo: str, base_branch: str, path: str, max_bytes: int
    ) -> tuple[str, str | None]:
        assert (github_repo, base_branch, path) == ("acme-org/atlas-service", "main", path)
        self.tip_reads += 1
        return TIP, self.tip_text


class _StubStore:
    """The Store methods the driver reaches; anything else fails with AttributeError."""

    def __init__(self, run: Run) -> None:
        self.run = run
        self.spawns: list[SpawnRecord] = []
        self.checkpoints: list[Checkpoint] = []
        self.artifacts: list[ArtifactVersion] = []
        self.verdicts: list[VerdictRecord] = []
        self.scans: list[CommitScan] = []
        self.gate_runs: list[GateRun] = []
        self.phases: list[str] = []

    def update_run_state(self, run_id: int, **kw: Any) -> Run:
        assert run_id == self.run.id
        if kw.get("phase") is not None:
            self.phases.append(kw["phase"])
        changes = {
            k: v
            for k, v in kw.items()
            if v is not None and k not in ("clear_worktree_path", "closed")
        }
        if kw.get("clear_worktree_path"):
            changes["worktree_path"] = None
        self.run = replace(self.run, **changes)
        return self.run

    def get_routing_snapshot(self) -> RoutingPolicySnapshot:
        return RoutingPolicySnapshot(
            tier_models={("claude", "strong"): "model-alpha-7"},
            roles={
                "cold_reviewer": RolePolicyConfig(
                    role_key="cold_reviewer",
                    default_tier="strong",
                    fresh_context_required=True,
                    floor_tier="strong",
                )
            },
            escalation_rungs={},
        )

    def start_spawn(self, **kw: Any) -> SpawnRecord:
        rec = SpawnRecord(
            id=len(self.spawns) + 1,
            run_id=kw["run_id"],
            role=kw["role"],
            host=kw["host"],
            configured_model=kw["configured_model"],
            actual_model=kw["actual_model"],
            override_reason=kw.get("override_reason"),
            attempt_no=kw["attempt_no"],
            is_rework=kw.get("is_rework", False),
            status="started",
            turns=None,
            input_tokens=None,
            cache_create_tokens=None,
            cache_read_tokens=None,
            output_tokens=None,
            advisor_tokens=None,
            started_at=NOW,
            ended_at=None,
            phase=kw.get("phase"),
        )
        self.spawns.append(rec)
        return rec

    def finish_spawn(
        self,
        spawn_id: int,
        *,
        status: SpawnStatus,
        usage: TokenUsage | None = None,
        actual_model: str | None = None,
    ) -> SpawnRecord:
        idx = spawn_id - 1
        self.spawns[idx] = replace(self.spawns[idx], status=status, ended_at=NOW)
        return self.spawns[idx]

    def list_spawns(self, run_id: int) -> list[SpawnRecord]:
        return list(self.spawns)

    def save_artifact(
        self,
        *,
        run_id: int,
        kind: ArtifactKind,
        name: str,
        content_text: str,
        git_base_sha: str | None = None,
        git_head_sha: str | None = None,
        created_by_spawn_id: int | None = None,
    ) -> ArtifactVersion:
        art = ArtifactVersion(
            id=500 + len(self.artifacts),
            run_id=run_id,
            kind=kind,
            name=name,
            version_no=1 + sum(1 for a in self.artifacts if a.name == name),
            sha256=hashlib.sha256(content_text.encode("utf-8")).hexdigest(),
            content_text=content_text,
            git_base_sha=git_base_sha,
            git_head_sha=git_head_sha,
            created_by_spawn_id=created_by_spawn_id,
            created_at=NOW,
        )
        self.artifacts.append(art)
        return art

    def get_artifact_by_id(self, artifact_id: int) -> ArtifactVersion | None:
        return next((a for a in self.artifacts if a.id == artifact_id), None)

    def record_verdict(
        self,
        *,
        run_id: int,
        spawn_id: int,
        review_mode: ReviewMode,
        decision: VerdictDecision,
        findings: Sequence[FindingInput] = (),
        checkpoint_id: int | None = None,
        artifact_version_id: int | None = None,
        git_head_sha: str | None = None,
        diff_sha: str | None = None,
    ) -> VerdictRecord:
        verdict_id = 900 + len(self.verdicts)
        verdict = VerdictRecord(
            id=verdict_id,
            run_id=run_id,
            checkpoint_id=checkpoint_id,
            spawn_id=spawn_id,
            review_mode=review_mode,
            artifact_version_id=artifact_version_id,
            git_head_sha=git_head_sha,
            diff_sha=diff_sha,
            decision=decision,
            findings=tuple(
                FindingRecord(
                    id=verdict_id * 10 + n,
                    verdict_id=verdict_id,
                    code=f.code,
                    severity=f.severity,
                    root_domain=f.root_domain,
                    anchor_path=f.anchor_path,
                    anchor_quote=f.anchor_quote,
                    summary=f.summary,
                    status="raised",
                    closed_by_spawn_id=None,
                    overrule_reason=None,
                    created_at=NOW,
                )
                for n, f in enumerate(findings)
            ),
            created_at=NOW,
        )
        self.verdicts.append(verdict)
        return verdict

    def list_verdicts(self, run_id: int, *, git_head_sha: str | None = None) -> list[VerdictRecord]:
        return [v for v in self.verdicts if git_head_sha is None or v.git_head_sha == git_head_sha]

    def record_commit_scan(
        self,
        *,
        run_id: int,
        commit_sha: str,
        surfaces: Sequence[SurfaceCode],
        risk_tags: Sequence[str],
    ) -> CommitScan:
        stored = next((s for s in self.scans if s.commit_sha == commit_sha), None)
        if stored is not None:
            return stored
        scan = CommitScan(
            id=len(self.scans) + 1,
            run_id=run_id,
            commit_sha=commit_sha,
            surfaces=tuple(sorted(surfaces)),
            risk_tags=tuple(sorted(risk_tags)),
            scanned_at=NOW,
        )
        self.scans.append(scan)
        return scan

    def list_commit_scans(self, run_id: int) -> list[CommitScan]:
        return list(self.scans)

    def add_gate_run(self, head_sha: str, gate_name: str, exit_code: int) -> None:
        self.gate_runs.append(
            GateRun(
                id=len(self.gate_runs) + 1,
                run_id=self.run.id,
                checkpoint_id=None,
                mode="local",
                head_sha=head_sha,
                gate_name=gate_name,
                exit_code=exit_code,
                duration_ms=10,
                log_text="ok" if exit_code == 0 else "FAIL",
                surfaces=(),
                created_at=NOW,
            )
        )

    def list_gate_runs(self, run_id: int, *, head_sha: str | None = None) -> list[GateRun]:
        return [g for g in self.gate_runs if head_sha is None or g.head_sha == head_sha]

    def create_checkpoint(
        self,
        *,
        run_id: int,
        kind: CheckpointKind,
        question: str,
        options: Sequence[CheckpointOption] = (),
        signals: Sequence[int] = (),
        artifact_version_id: int | None = None,
    ) -> Checkpoint:
        cp = Checkpoint(
            id=100 + len(self.checkpoints),
            run_id=run_id,
            seq_no=len(self.checkpoints) + 1,
            kind=kind,
            status="open",
            artifact_version_id=artifact_version_id,
            question=question,
            options=tuple(options),
            signals=tuple(signals),
            decision_text=None,
            decided_source=None,
            raised_at=NOW,
            resolved_at=None,
        )
        self.checkpoints.append(cp)
        return cp

    def list_checkpoints(self, run_id: int, *, open_only: bool = False) -> list[Checkpoint]:
        return [cp for cp in self.checkpoints if not open_only or cp.status == "open"]

    def resolve_latest(self, decision: str) -> None:
        self.checkpoints[-1] = replace(
            self.checkpoints[-1], status="resolved", decision_text=decision, resolved_at=NOW
        )

    def seed_mage_spawns(self, n: int) -> None:
        for _ in range(n):
            rec = self.start_spawn(
                run_id=self.run.id,
                role="mage",
                host="claude",
                configured_model="model-alpha-7",
                actual_model="model-alpha-7",
                attempt_no=1,
                phase="coding",
            )
            self.finish_spawn(rec.id, status="complete")


CoderAction = Callable[["_StubGit"], str]


class _StubHost:
    """`BuildHost` over the stub store and git. Coder passes run scripted actions; the fork and
    checkpoint steps mirror `StepWorker`'s."""

    def __init__(self, store: _StubStore, git: _StubGit) -> None:
        self.store = store
        self.git = git
        self.coder_actions: list[CoderAction] = []
        self.coder_calls: list[tuple[int, str]] = []
        self.gate_results: list[tuple[bool, str]] = []
        self.gate_heads: list[str | None] = []
        self.gate_commits: list[tuple[str, ...]] = []
        self.setup_calls = 0
        self.park_phases: list[str] = []
        self.feedback_reads = 0
        self.events: list[str] = []
        self.merge_checkpoint_heads: list[str | None] = []
        self.terminal_checks: list[Callable[[Run, Project], None] | None] = []

    def setup_delivery(self, run: Run, project: Project) -> Run:
        self.setup_calls += 1
        self.events.append("setup")
        return self.store.update_run_state(
            run.id, status="running", phase="coding", base_sha=BASE, head_sha=self.git.head()
        )

    def run_coder_pass(
        self,
        run: Run,
        project: Project,
        *,
        bounce_no: int,
        feedback_notes: str,
        extra_context: str = "",
    ) -> tuple[Run, str]:
        assert extra_context == ""
        self.coder_calls.append((bounce_no, feedback_notes))
        self.events.append("mage")
        self.store.seed_mage_spawns(1)
        action = self.coder_actions.pop(0) if self.coder_actions else _commit("src/atlas/x.py")
        dirty = action(self.git)
        if dirty:
            return run, dirty
        return (
            self.store.update_run_state(
                run.id, status="running", phase="local_gates", head_sha=self.git.head()
            ),
            "",
        )

    def run_local_gates(self, run: Run, project: Project) -> tuple[bool, str]:
        self.gate_heads.append(run.head_sha)
        self.events.append("gates")
        if self.gate_commits:  # a gate command that commits; the store's head stays behind
            self.git.add(*self.gate_commits.pop(0))
        return self.gate_results.pop(0) if self.gate_results else (True, "")

    def run_cold_review_pass(self, run: Run, project: Project) -> tuple[bool, str]:
        raise AssertionError("bureau-lite never runs the full-diff cold review")

    def open_merge_checkpoint(self, run: Run, project: Project) -> None:
        # Records only: no store checkpoint or phase, so the boundary assertions stay exact.
        self.merge_checkpoint_heads.append(run.head_sha)

    def handle_merge_decision(
        self,
        run: Run,
        project: Project,
        *,
        heartbeat: Any,
        terminal_check: Callable[[Run, Project], None] | None = None,
    ) -> None:
        self.events.append("merge_decision")
        self.terminal_checks.append(terminal_check)

    def handle_adjudication_decision(
        self, run: Run, project: Project, *, park_phase: str = "awaiting_adjudication"
    ) -> tuple[bool, str]:
        self.park_phases.append(park_phase)
        forks = [cp for cp in self.store.checkpoints if cp.kind == "genuine_fork"]
        latest = forks[-1]
        if latest.status == "open":
            self.store.update_run_state(run.id, status="awaiting_human", phase=park_phase)
            return False, ""
        if latest.decision_text == "cancel":
            self.store.update_run_state(run.id, status="cancelled", phase="cancelled")
            return False, ""
        return True, "ADJUDICATION-FEEDBACK"

    def park_for_human_escalation(self, run: Run, *, question: str) -> None:
        self.open_checkpoint(
            run,
            kind="genuine_fork",
            question=question,
            options=(
                CheckpointOption(ordinal=1, option_key="retry", label="Retry coder pass"),
                CheckpointOption(ordinal=2, option_key="cancel", label="Cancel run"),
            ),
            signals=(1,),
            status="awaiting_human",
            phase="awaiting_adjudication",
        )

    def open_checkpoint(
        self,
        run: Run,
        *,
        kind: CheckpointKind,
        question: str,
        options: Sequence[CheckpointOption] = (),
        signals: Sequence[int] = (),
        artifact_version_id: int | None = None,
        status: RunStatus,
        phase: str,
    ) -> Checkpoint:
        cp = self.store.create_checkpoint(
            run_id=run.id,
            kind=kind,
            question=question,
            options=options,
            signals=signals,
            artifact_version_id=artifact_version_id,
        )
        self.store.update_run_state(run.id, status=status, phase=phase)
        return cp

    def count_prior_coder_spawns(self, run_id: int) -> int:
        return sum(1 for s in self.store.spawns if s.role == "mage")

    def cold_task_markdown(self, run: Run) -> str:
        return f"# Task\n\n{run.title}\n"

    def latest_task_brief(self, run_id: int) -> str:
        return "Add a report summary."

    def latest_failure_feedback(self, run: Run) -> str:
        self.feedback_reads += 1
        return "STORED-FAILURE-FEEDBACK"


def _commit(*paths: str) -> CoderAction:
    def action(git: _StubGit) -> str:
        git.add(*paths)
        return ""

    return action


def _dirty(git: _StubGit) -> str:
    return "uncommitted files remain"


class _Reviewer:
    """Scripted cold reviewer: each review pops one decision; an unexpected spawn fails."""

    def __init__(self, decisions: Sequence[str] = ()) -> None:
        self.decisions = list(decisions)
        self.specs: list[SpawnSpec] = []
        self.patches: list[bytes] = []
        self.on_review: Callable[[], None] | None = None

    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        assert spec.role == "cold_reviewer", f"unexpected spawn {spec.role}"
        assert self.decisions, "no cold review was expected here"
        self.specs.append(spec)
        self.patches.append((spec.cwd / "diff.patch").read_bytes())
        if self.on_review is not None:
            self.on_review()
        decision = self.decisions.pop(0)
        files = {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in spec.cwd.iterdir()
            if p.name != "artifacts.sha256"
        }
        payload = {
            "decision": decision,
            "diff_sha": files["diff.patch"],
            "artifacts_read": files,
            "findings": [FINDING] if decision == "BLOCKED" else [],
        }
        return ProviderResult(
            status="complete", output_text=json.dumps(payload), usage=TokenUsage(turns=1)
        )


class _Heartbeat:
    def assert_active(self) -> None:
        return None


class _H:
    def __init__(self, tmp_path: Path, phase: str, reviews: Sequence[str] = ()) -> None:
        self.git = _StubGit()
        self.store = _StubStore(_run(phase))
        self.host = _StubHost(self.store, self.git)
        self.reviewer = _Reviewer(reviews)
        self.reviewer.on_review = lambda: self.host.events.append("review")
        stage_root = tmp_path / "stage"
        stage_root.mkdir()
        store = cast(Store, self.store)
        self.driver = BureauLiteDriver(
            store,
            GuaranteedSpawnRunner(store, self.reviewer),
            cast(GitWorktreeManager, self.git),
            stage_root,
            cast(BuildHost, self.host),
        )

    def commits(self, *path_sets: Sequence[str]) -> list[str]:
        """Add commits and point the run's HEAD at the last one (a coder pass already ran)."""
        shas = [self.git.add(*paths) for paths in path_sets]
        self.store.run = replace(self.store.run, head_sha=self.git.head())
        return shas

    def drive(self, heartbeat: Heartbeat | None = None) -> None:
        self.driver.drive(self.store.run, PROJECT, heartbeat or _Heartbeat())

    def roles(self) -> list[str]:
        return [s.role for s in self.store.spawns]

    def unit_patches(self) -> list[ArtifactVersion]:
        return [a for a in self.store.artifacts if a.name == "unit.patch"]


def _reaches_merge_checkpoint(h: _H) -> None:
    """Drive once; the passing boundary asks the host for the merge checkpoint, at HEAD."""
    h.drive()
    assert h.host.merge_checkpoint_heads == [h.git.head()]
    assert h.store.run.head_sha == h.git.head()


# --- construction and phase guards ------------------------------------------------------------


class _Untouchable:
    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"constructor touched {name}")


def test_constructor_makes_no_store_or_git_call(tmp_path: Path) -> None:
    nothing = cast(Any, _Untouchable())
    BureauLiteDriver(nothing, nothing, nothing, tmp_path, nothing)


def test_coder_budget_matches_build_review_cold() -> None:
    assert bureau_lite.MAX_CODER_BOUNCES == runner.MAX_CODER_BOUNCES


@pytest.mark.parametrize("phase", ["cold_review", "triage", "repro", "complete", "failed"])
def test_unknown_phase_refuses_without_spawn(tmp_path: Path, phase: str) -> None:
    h = _H(tmp_path, phase)
    with pytest.raises(InvalidRequestError, match=UNKNOWN_PHASE):
        h.drive()
    assert h.store.spawns == [] and h.host.events == [] and h.store.phases == []


def test_awaiting_merge_approval_hands_the_terminal_check_to_the_host(tmp_path: Path) -> None:
    h = _H(tmp_path, "awaiting_merge_approval")
    h.drive()
    assert h.host.events == ["merge_decision"]
    assert h.host.terminal_checks == [h.driver.terminal_check]
    assert h.store.spawns == [] and h.store.phases == [] and h.git.tag_read_shas == []


# --- queued: the tag pre-check ----------------------------------------------------------------


def test_malformed_tags_refused_before_setup(tmp_path: Path) -> None:
    h = _H(tmp_path, "queued")
    h.git.tip_text = MALFORMED_TAGS
    with pytest.raises(InvalidRequestError, match="invalid risk_tags block"):
        h.drive()
    assert h.git.tip_reads == 1
    assert h.host.setup_calls == 0
    assert h.store.spawns == [] and h.store.phases == []


def test_queued_without_tags_file_sets_up_and_codes(tmp_path: Path) -> None:
    h = _H(tmp_path, "queued")
    h.git.tip_text = None
    h.host.coder_actions = [_commit("docs/notes.md")]
    _reaches_merge_checkpoint(h)
    assert h.host.events == ["setup", "mage", "gates"]
    # The authoritative read is at base_sha, after setup.
    assert h.git.tag_read_shas == [BASE]


# --- risk scan and unit review window ---------------------------------------------------------


def test_window_starts_before_first_flagged_commit_and_ends_at_head(tmp_path: Path) -> None:
    h = _H(tmp_path, "local_gates", reviews=["APPROVED"])
    c1, c2, c3 = h.commits(["docs/a.md"], ["src/atlas/reports/summary.py"], ["docs/b.md"])
    _reaches_merge_checkpoint(h)

    assert h.git.tag_read_shas == [BASE]
    assert [s.commit_sha for s in h.store.scans] == [c1, c2, c3]
    assert [s.flagged for s in h.store.scans] == [False, True, False]
    assert h.store.scans[1].risk_tags == ("atlas-reports",)
    assert h.git.window_bases == [c1]
    (patch,) = h.unit_patches()
    assert (patch.kind, patch.git_base_sha, patch.git_head_sha) == ("diff", c1, c3)
    (verdict,) = h.store.verdicts
    assert verdict.review_mode == "build_diff"
    assert verdict.artifact_version_id == patch.id
    assert verdict.git_head_sha == c3
    assert [(s.role, s.phase) for s in h.store.spawns] == [("cold_reviewer", "unit_review")]
    assert h.host.events == ["review", "gates"]
    assert h.store.phases[:3] == ["risk_scan", "unit_review", "phase_gates"]
    assert h.store.phases[-1] == "phase_boundary"
    assert h.store.checkpoints == []


def test_tags_are_read_at_base_not_elsewhere(tmp_path: Path) -> None:
    h = _H(tmp_path, "risk_scan", reviews=["APPROVED"])
    h.git.tags_elsewhere = None  # a driver reading anywhere but base_sha sees no tags
    h.commits(["src/atlas/reports/summary.py"])
    _reaches_merge_checkpoint(h)
    assert h.store.scans[0].risk_tags == ("atlas-reports",)
    assert len(h.reviewer.specs) == 1


def test_unflagged_commits_get_no_review(tmp_path: Path) -> None:
    h = _H(tmp_path, "local_gates")
    h.commits(["docs/a.md"], ["docs/b.md"])
    _reaches_merge_checkpoint(h)
    assert len(h.store.scans) == 2 and not any(s.flagged for s in h.store.scans)
    assert h.store.spawns == [] and h.unit_patches() == []


def test_flagged_head_commit_is_covered_by_its_window(tmp_path: Path) -> None:
    """The flagged commit is the window's HEAD: a driver that drops the head from a verdict's
    range leaves it unreviewed and parks at the boundary instead of passing."""
    h = _H(tmp_path, "local_gates", reviews=["APPROVED"])
    c1, c2 = h.commits(["docs/a.md"], ["migrations/0002_atlas.sql"])
    _reaches_merge_checkpoint(h)
    (patch,) = h.unit_patches()
    assert (patch.git_base_sha, patch.git_head_sha) == (c1, c2)
    assert h.store.checkpoints == []
    report = h.driver.coverage_report(h.store.run, PROJECT)
    assert report.ok


def test_unresolvable_verdict_range_covers_nothing(tmp_path: Path) -> None:
    h = _H(tmp_path, "local_gates", reviews=["APPROVED"])
    c1, c2 = h.commits(["docs/a.md"], ["migrations/0002_atlas.sql"])
    h.git.unresolvable.add((c1, c2))
    h.drive()
    # One review only (no re-review loop), then the boundary refuses.
    assert len(h.reviewer.specs) == 1
    (cp,) = h.store.checkpoints
    assert cp.kind == "genuine_fork"
    assert (h.store.run.status, h.store.run.phase) == (
        "awaiting_human",
        "awaiting_boundary_adjudication",
    )
    assert h.host.merge_checkpoint_heads == []


def test_resume_in_unit_review_rescans_and_reviews(tmp_path: Path) -> None:
    h = _H(tmp_path, "unit_review", reviews=["APPROVED"])
    h.commits(["migrations/0002_atlas.sql"])
    _reaches_merge_checkpoint(h)
    assert h.roles() == ["cold_reviewer"] and len(h.store.scans) == 1


OLD_BASE_COMMIT = "a" * 40  # an older commit of base history, never listed


def test_merge_scan_reads_every_parent(tmp_path: Path) -> None:
    """A merge of two listed commits whose first-parent diff is clean: the S2 lines show only
    against its second parent, and its scan row still carries S2."""
    h = _H(tmp_path, "local_gates", reviews=["APPROVED"])
    c1, c2, merge = h.commits(["docs/a.md"], ["docs/b.md"], ["docs/merge.md"])
    h.git.parents[merge] = (c2, c1)
    h.git.side_diffs[(merge, c1)] = (
        "diff --git a/src/pay.py b/src/pay.py\n+stripe.charge(amount)\n",
        ("src/pay.py",),
    )
    _reaches_merge_checkpoint(h)
    rows = {s.commit_sha: s for s in h.store.scans}
    assert rows[merge].surfaces == ("S2",) and rows[merge].flagged
    assert not rows[c1].flagged and not rows[c2].flagged
    assert h.git.window_bases == [c2]


@pytest.mark.parametrize("parents", [(OLD_BASE_COMMIT, BASE), (BASE, OLD_BASE_COMMIT), ()])
def test_commit_with_a_parent_outside_the_range_fails_the_scan(
    tmp_path: Path, parents: tuple[str, ...]
) -> None:
    """Refused before any scan row, review or gate; never a fork or a merge checkpoint."""
    h = _H(tmp_path, "local_gates", reviews=["APPROVED"])
    _c1, c2 = h.commits(["docs/a.md"], ["docs/b.md"])
    h.git.parents[c2] = parents
    with pytest.raises(BureauError) as caught:
        h.drive()
    assert str(caught.value) == OUTSIDE_PARENT_REFUSAL
    assert type(caught.value) is BureauError
    assert h.store.scans == [] and h.store.spawns == [] and h.store.checkpoints == []
    assert h.host.events == [] and h.host.merge_checkpoint_heads == []


def test_boundary_and_terminal_check_refuse_a_parent_outside_the_range(tmp_path: Path) -> None:
    """Scans already stored (from before the history changed) do not help: `close_phase`
    raises instead of parking at its fork, and so does the merge's terminal check."""
    h = _H(tmp_path, "phase_boundary")
    (c1,) = h.commits(["docs/a.md"])
    h.store.record_commit_scan(run_id=7, commit_sha=c1, surfaces=(), risk_tags=())
    h.store.add_gate_run(c1, "git-diff-check", 0)
    h.git.parents[c1] = (OLD_BASE_COMMIT, BASE)
    with pytest.raises(BureauError) as caught:
        h.driver.close_phase(h.store.run, PROJECT)
    assert str(caught.value) == OUTSIDE_PARENT_REFUSAL
    with pytest.raises(BureauError) as at_merge:
        h.driver.terminal_check(h.store.run, PROJECT)
    assert str(at_merge.value) == OUTSIDE_PARENT_REFUSAL
    assert h.store.checkpoints == [] and h.store.phases == []


# --- bounces ----------------------------------------------------------------------------------


def test_blocked_window_bounces_to_coding_with_findings(tmp_path: Path) -> None:
    h = _H(tmp_path, "local_gates", reviews=["BLOCKED", "APPROVED"])
    (c1,) = h.commits(["migrations/0002_atlas.sql"])
    h.host.coder_actions = [_commit("migrations/0003_fix.sql")]
    _reaches_merge_checkpoint(h)

    assert h.host.events == ["review", "mage", "review", "gates"]
    (call,) = h.host.coder_calls
    assert call[0] == 0
    assert "FINDING-SUMMARY-TEXT" in call[1] and "missing-index" in call[1]
    # The second window keeps the same base and runs to the new HEAD.
    assert h.git.window_bases == [BASE, BASE]
    assert [p.git_head_sha for p in h.unit_patches()] == [c1, h.git.head()]
    assert h.store.checkpoints == []


def test_blocked_exhaustion_parks_at_awaiting_adjudication(tmp_path: Path) -> None:
    h = _H(tmp_path, "coding", reviews=["BLOCKED"] * 3)
    h.host.coder_actions = [_commit(f"migrations/000{n}.sql") for n in (2, 3, 4)]
    h.drive()
    assert h.roles().count("mage") == 3
    assert h.roles().count("cold_reviewer") == 3
    (cp,) = h.store.checkpoints
    assert cp.kind == "genuine_fork" and cp.status == "open"
    assert [o.option_key for o in cp.options] == ["retry", "cancel"]
    assert "after 3 coder attempt(s)" in cp.question
    assert (h.store.run.status, h.store.run.phase) == ("awaiting_human", "awaiting_adjudication")
    assert h.host.merge_checkpoint_heads == []


def test_red_gates_bounce_with_the_gate_summary(tmp_path: Path) -> None:
    h = _H(tmp_path, "local_gates")
    h.commits(["docs/a.md"])
    h.host.gate_results = [(False, "GATE-SUMMARY"), (True, "")]
    _reaches_merge_checkpoint(h)
    assert h.host.events == ["gates", "mage", "gates"]
    assert "GATE-SUMMARY" in h.host.coder_calls[0][1]
    assert h.host.gate_heads == [_sha(1), _sha(2)]


def test_dirty_tree_bounces_as_build_review_cold(tmp_path: Path) -> None:
    h = _H(tmp_path, "coding")
    h.host.coder_actions = [_dirty, _commit("docs/a.md")]
    _reaches_merge_checkpoint(h)
    assert [c[1] for c in h.host.coder_calls][1].startswith("Fix uncommitted working-tree state")


def test_dirty_tree_exhaustion_parks_with_its_own_question(tmp_path: Path) -> None:
    h = _H(tmp_path, "coding")
    h.host.coder_actions = [_dirty, _dirty, _dirty]
    h.drive()
    assert h.host.events == ["mage", "mage", "mage"]
    assert [c[1] for c in h.host.coder_calls] == [
        "",
        "Fix uncommitted working-tree state:\nuncommitted files remain",
        "Fix uncommitted working-tree state:\nuncommitted files remain",
    ]
    (cp,) = h.store.checkpoints
    assert cp.kind == "genuine_fork" and cp.status == "open"
    assert cp.question == "Coder left uncommitted files after 3 attempt(s). Retry or cancel?"
    assert (h.store.run.status, h.store.run.phase) == ("awaiting_human", "awaiting_adjudication")
    assert h.roles().count("mage") == 3
    assert h.store.phases.count("coding") == 2
    assert h.host.merge_checkpoint_heads == []


def test_coding_resume_rebuilds_feedback_from_stored_state(tmp_path: Path) -> None:
    h = _H(tmp_path, "coding")
    h.store.seed_mage_spawns(1)
    _reaches_merge_checkpoint(h)
    assert h.host.feedback_reads == 1
    assert h.host.coder_calls[0] == (1, "STORED-FAILURE-FEEDBACK")


# --- the phase boundary -----------------------------------------------------------------------


def test_boundary_refusal_shape(tmp_path: Path) -> None:
    h = _H(tmp_path, "phase_boundary")
    c1, c2 = h.commits(["migrations/0002_atlas.sql"], ["docs/a.md"])
    h.store.record_commit_scan(run_id=7, commit_sha=c1, surfaces=("S1",), risk_tags=())
    h.drive()

    (cp,) = h.store.checkpoints
    assert cp.kind == "genuine_fork" and cp.status == "open"
    assert [(o.ordinal, o.option_key) for o in cp.options] == [(1, "retry"), (2, "cancel")]
    assert cp.signals == (1,)
    assert cp.question == (
        f"phase coverage incomplete: 1 unscanned commit(s) [{c2[:8]}],"
        f" 1 flagged commit(s) without a passing cold verdict [{c1[:8]}]."
        " Rescan and review again, or cancel?"
    )
    assert (h.store.run.status, h.store.run.phase) == (
        "awaiting_human",
        "awaiting_boundary_adjudication",
    )
    assert h.host.merge_checkpoint_heads == []
    assert h.store.spawns == []


def test_gate_commit_past_the_stored_head_fails_the_boundary(tmp_path: Path) -> None:
    """A gate command commits a flagged file and the store's head stays behind: the boundary
    fails with fixed text, never passes and never opens a checkpoint."""
    h = _H(tmp_path, "phase_gates")
    (c1,) = h.commits(["docs/a.md"])
    h.store.record_commit_scan(run_id=7, commit_sha=c1, surfaces=(), risk_tags=())
    h.host.gate_commits = [("migrations/0002_atlas.sql",)]
    with pytest.raises(BureauError) as caught:
        h.drive()
    assert str(caught.value) == BOUNDARY_HEAD_MOVED
    assert h.store.checkpoints == [] and h.store.spawns == []
    assert h.host.merge_checkpoint_heads == []


GATED_PROJECT = replace(
    PROJECT,
    gates=(ProjectGate(name="lint", command="lint"), ProjectGate(name="unittest", command="t")),
)


def _fully_covered(h: _H) -> str:
    """One scanned, unflagged commit at HEAD: the coverage half of the terminal check passes."""
    (c1,) = h.commits(["docs/a.md"])
    h.store.record_commit_scan(run_id=7, commit_sha=c1, surfaces=(), risk_tags=())
    assert h.driver.coverage_report(h.store.run, GATED_PROJECT).ok
    return c1


@pytest.mark.parametrize(
    ("unittest_at", "unittest_exit", "message"),
    [
        ("elsewhere", 0, "missing gate runs at HEAD"),  # green, but not at HEAD
        ("head", 1, "failing gates at HEAD"),
    ],
)
def test_terminal_check_requires_gates_at_head(
    tmp_path: Path, unittest_at: str, unittest_exit: int, message: str
) -> None:
    h = _H(tmp_path, "awaiting_merge_approval")
    head = _fully_covered(h)
    h.store.add_gate_run(head, "lint", 0)
    h.store.add_gate_run(head if unittest_at == "head" else BASE, "unittest", unittest_exit)
    with pytest.raises(GatePairingError, match=message):
        h.driver.terminal_check(h.store.run, GATED_PROJECT)
    assert h.store.checkpoints == [] and h.store.phases == []


def test_terminal_check_without_project_gates_needs_green_evidence_at_head(
    tmp_path: Path,
) -> None:
    h = _H(tmp_path, "awaiting_merge_approval")
    head = _fully_covered(h)
    with pytest.raises(GatePairingError, match="no green gate evidence at HEAD"):
        h.driver.terminal_check(h.store.run, PROJECT)
    h.store.add_gate_run(head, "git-diff-check", 0)
    h.driver.terminal_check(h.store.run, PROJECT)


def test_terminal_check_needs_no_verdict_at_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = _H(tmp_path, "awaiting_merge_approval")
    head = _fully_covered(h)
    h.store.add_gate_run(head, "lint", 0)
    h.store.add_gate_run(head, "unittest", 0)
    reads: list[str | None] = []
    real_list_verdicts = h.store.list_verdicts

    def list_verdicts(run_id: int, *, git_head_sha: str | None = None) -> list[VerdictRecord]:
        reads.append(git_head_sha)
        return real_list_verdicts(run_id, git_head_sha=git_head_sha)

    monkeypatch.setattr(h.store, "list_verdicts", list_verdicts)
    assert h.store.verdicts == []
    h.driver.terminal_check(h.store.run, GATED_PROJECT)
    # Only the coverage evidence read (every verdict of the run); never a read bound to HEAD.
    assert reads == [None]
    assert h.store.checkpoints == [] and h.store.phases == [] and h.store.spawns == []


def test_terminal_check_refuses_a_coverage_gap_before_the_gates(tmp_path: Path) -> None:
    h = _H(tmp_path, "awaiting_merge_approval")
    (c1,) = h.commits(["migrations/0002_atlas.sql"])
    h.store.record_commit_scan(run_id=7, commit_sha=c1, surfaces=("S1",), risk_tags=())
    h.store.add_gate_run(c1, "lint", 0)
    h.store.add_gate_run(c1, "unittest", 0)
    with pytest.raises(GatePairingError, match="phase coverage incomplete"):
        h.driver.terminal_check(h.store.run, GATED_PROJECT)
    # No fork at merge time: the gap fails the run, it never parks at the boundary.
    assert h.store.checkpoints == [] and h.store.phases == []


def test_close_phase_passes_on_full_coverage(tmp_path: Path) -> None:
    h = _H(tmp_path, "phase_boundary")
    (c1,) = h.commits(["docs/a.md"])
    h.store.record_commit_scan(run_id=7, commit_sha=c1, surfaces=(), risk_tags=())
    assert h.driver.close_phase(h.store.run, PROJECT) is True
    assert h.store.checkpoints == [] and h.store.phases == []


def test_lost_lease_after_a_passing_boundary_opens_no_merge_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As in `build-review-cold`, the heartbeat is checked between a passing boundary and the
    merge checkpoint: the lease is lost only once `close_phase` has returned True."""
    h = _H(tmp_path, "phase_boundary")
    (c1,) = h.commits(["docs/a.md"])
    h.store.record_commit_scan(run_id=7, commit_sha=c1, surfaces=(), risk_tags=())
    boundary_passed: list[bool] = []
    real_close_phase = h.driver.close_phase

    def close_phase(run: Run, project: Project) -> bool:
        passed = real_close_phase(run, project)
        boundary_passed.append(passed)
        return passed

    class _LosesLeaseAfterBoundary:
        def assert_active(self) -> None:
            if boundary_passed == [True]:
                raise runner.LeaseLostError("lease lost after the boundary")

    monkeypatch.setattr(h.driver, "close_phase", close_phase)
    with pytest.raises(runner.LeaseLostError):
        h.drive(_LosesLeaseAfterBoundary())
    assert boundary_passed == [True]
    assert h.host.merge_checkpoint_heads == []
    assert h.store.checkpoints == []


class _LosesLeaseWhen:
    """A heartbeat that is fine until `lost()` turns true, then raises on every check."""

    def __init__(self, lost: Callable[[], bool]) -> None:
        self.lost = lost

    def assert_active(self) -> None:
        if self.lost():
            raise runner.LeaseLostError("lease lost")


@pytest.mark.parametrize("decision", ["APPROVED", "BLOCKED"])
def test_lost_lease_during_the_unit_review_records_nothing(tmp_path: Path, decision: str) -> None:
    """The verdict is coverage evidence: a worker whose lease lapsed while the reviewer ran
    saves no `unit.patch`, records no verdict and writes no phase after the review."""
    h = _H(tmp_path, "local_gates", reviews=[decision])
    h.commits(["migrations/0002_atlas.sql"])
    with pytest.raises(runner.LeaseLostError):
        h.drive(_LosesLeaseWhen(lambda: "review" in h.host.events))
    assert h.host.events == ["review"]
    assert h.store.artifacts == [] and h.store.verdicts == []
    assert h.store.phases == ["risk_scan", "unit_review"]
    assert h.store.checkpoints == []


def test_lost_lease_before_the_bounce_write_keeps_the_phase(tmp_path: Path) -> None:
    """A red gate bounces; a lapsed lease stops the worker before it moves the run to `coding`."""
    h = _H(tmp_path, "local_gates")
    h.commits(["docs/a.md"])
    h.host.gate_results = [(False, "GATE-SUMMARY")]
    with pytest.raises(runner.LeaseLostError):
        h.drive(_LosesLeaseWhen(lambda: "gates" in h.host.events))
    assert h.host.events == ["gates"]
    assert "coding" not in h.store.phases
    assert h.store.phases[-1] == "phase_gates"


class _LosesLeaseFromCall:
    """A heartbeat whose `k`-th check and every later one raise. It lets one check be
    passed and the next one lost, so each of two adjacent checks is pinned on its own."""

    def __init__(self, k: int) -> None:
        self.k = k
        self.calls = 0

    def assert_active(self) -> None:
        self.calls += 1
        if self.calls >= self.k:
            raise runner.LeaseLostError("lease lost")


def test_lost_lease_during_a_clean_coder_pass_writes_no_scan_phase(tmp_path: Path) -> None:
    """The coder commits cleanly but the lease lapsed while it ran: the worker stops before it
    moves the run to `risk_scan`, so no scan, review or gate follows."""
    h = _H(tmp_path, "coding")
    with pytest.raises(runner.LeaseLostError):
        h.drive(_LosesLeaseWhen(lambda: "mage" in h.host.events))
    assert h.host.events == ["mage"]
    assert "risk_scan" not in h.store.phases
    assert h.store.scans == [] and h.store.artifacts == []
    assert h.roles() == ["mage"]


@pytest.mark.parametrize(
    "heartbeat",
    [
        # Every check after the coder pass fails. On this path the post-coder check and the
        # pre-write check give the same outcome; the clean-pass test pins the former alone.
        "lost-after-the-coder",
        # Pins the pre-write check alone: the post-coder check passes, the next one fails.
        "lost-before-the-bounce-write",
    ],
)
def test_lost_lease_after_a_dirty_coder_pass_writes_no_bounce(
    tmp_path: Path, heartbeat: str
) -> None:
    """The coder leaves uncommitted files and the lease lapses: no bounce to `coding`, no
    second coder spawn, no fork. Checks in a coding-phase drive: 1 at the top of the loop,
    2 after the coder pass, 3 before the bounce write."""
    h = _H(tmp_path, "coding")
    h.host.coder_actions = [_dirty, _commit("docs/a.md")]
    beat: Heartbeat = (
        _LosesLeaseWhen(lambda: "mage" in h.host.events)
        if heartbeat == "lost-after-the-coder"
        else _LosesLeaseFromCall(3)
    )
    with pytest.raises(runner.LeaseLostError):
        h.drive(beat)
    assert h.host.events == ["mage"]
    assert h.roles() == ["mage"] and len(h.host.coder_calls) == 1
    assert "coding" not in h.store.phases
    assert h.store.checkpoints == []


def test_lost_lease_after_green_gates_writes_no_boundary_phase(tmp_path: Path) -> None:
    """Green gates; a lease that lapsed while they ran stops the worker before it moves the run
    to `phase_boundary` (or reaches the boundary at all)."""
    h = _H(tmp_path, "local_gates")
    h.commits(["docs/a.md"])
    with pytest.raises(runner.LeaseLostError):
        h.drive(_LosesLeaseWhen(lambda: "gates" in h.host.events))
    assert h.host.events == ["gates"]
    assert "phase_boundary" not in h.store.phases
    assert h.store.phases[-1] == "phase_gates"
    assert h.host.merge_checkpoint_heads == [] and h.store.checkpoints == []


def test_lost_lease_before_the_exhaustion_park_opens_no_fork(tmp_path: Path) -> None:
    """The third BLOCKED verdict exhausts the budget; a lapsed lease stops the park."""
    h = _H(tmp_path, "coding", reviews=["BLOCKED"] * 3)
    h.host.coder_actions = [_commit(f"migrations/000{n}.sql") for n in (2, 3, 4)]
    with pytest.raises(runner.LeaseLostError):
        h.drive(_LosesLeaseWhen(lambda: len(h.store.verdicts) == 3))
    assert len(h.store.verdicts) == 3
    assert h.store.checkpoints == []
    assert h.store.run.phase != "awaiting_adjudication"


# --- the two forks ----------------------------------------------------------------------------


def _parked_at(h: _H, phase: str, decision: str | None) -> None:
    """A fork checkpoint as `close_phase` / `park_for_human_escalation` leave it."""
    h.host.open_checkpoint(
        h.store.run,
        kind="genuine_fork",
        question="?",
        options=(),
        signals=(1,),
        status="awaiting_human",
        phase=phase,
    )
    h.store.phases.clear()
    if decision is not None:
        h.store.resolve_latest(decision)
        h.store.run = replace(h.store.run, status="running")


def test_boundary_retry_resumes_at_risk_scan(tmp_path: Path) -> None:
    h = _H(tmp_path, "phase_boundary", reviews=["BLOCKED", "APPROVED"])
    (c1,) = h.commits(["migrations/0002_atlas.sql"])  # never scanned: the gap
    h.store.seed_mage_spawns(3)  # the old budget is spent
    _parked_at(h, "awaiting_boundary_adjudication", "retry")
    h.host.coder_actions = [_commit("migrations/0003_fix.sql")]
    _reaches_merge_checkpoint(h)

    assert h.host.park_phases == ["awaiting_boundary_adjudication"]
    assert h.store.phases[0] == "risk_scan"
    # No coder spawn before the rescan and its review.
    assert h.host.events[0] == "review"
    assert h.store.scans[0].commit_sha == c1
    # The BLOCKED re-review gets a fresh bounce: 3 prior spawns + 1 + MAX_CODER_BOUNCES.
    assert h.host.events == ["review", "mage", "review", "gates"]
    assert h.roles().count("mage") == 4
    assert h.host.coder_calls[0][1].startswith("Address Cold Challenger blocker(s)")


def test_boundary_fork_open_stays_in_its_phase(tmp_path: Path) -> None:
    h = _H(tmp_path, "awaiting_boundary_adjudication")
    h.commits(["docs/a.md"])
    _parked_at(h, "awaiting_boundary_adjudication", None)
    h.drive()
    assert h.host.park_phases == ["awaiting_boundary_adjudication"]
    assert (h.store.run.status, h.store.run.phase) == (
        "awaiting_human",
        "awaiting_boundary_adjudication",
    )
    assert h.store.spawns == [] and h.host.events == []
    assert h.host.merge_checkpoint_heads == []


def test_boundary_cancel_closes_without_spawning(tmp_path: Path) -> None:
    h = _H(tmp_path, "awaiting_boundary_adjudication")
    h.commits(["docs/a.md"])
    _parked_at(h, "awaiting_boundary_adjudication", "cancel")
    h.drive()
    assert h.store.run.phase == "cancelled"
    assert h.store.spawns == [] and h.host.events == []
    assert h.host.merge_checkpoint_heads == []


def test_exhaustion_retry_resumes_coding(tmp_path: Path) -> None:
    h = _H(tmp_path, "awaiting_adjudication", reviews=["BLOCKED", "APPROVED"])
    h.commits(["migrations/0002_atlas.sql"])
    h.store.seed_mage_spawns(3)
    _parked_at(h, "awaiting_adjudication", "retry")
    h.host.coder_actions = [_commit("migrations/0003_fix.sql"), _commit("migrations/0004.sql")]
    _reaches_merge_checkpoint(h)

    assert h.host.park_phases == ["awaiting_adjudication"]
    assert h.store.phases[0] == "coding"
    # Coder first, with the adjudication feedback; then a bounce the reset budget allows.
    assert h.host.events == ["mage", "review", "mage", "review", "gates"]
    assert h.host.coder_calls[0] == (3, "ADJUDICATION-FEEDBACK")
    assert h.roles().count("mage") == 5


class _LostLease:
    def assert_active(self) -> None:
        raise runner.LeaseLostError("lease lost before the fork handler")


@pytest.mark.parametrize("phase", ["awaiting_adjudication", "awaiting_boundary_adjudication"])
@pytest.mark.parametrize("decision", ["retry", "cancel", None])
def test_lost_lease_before_the_fork_handler_never_calls_it(
    tmp_path: Path, phase: str, decision: str | None
) -> None:
    """The handler writes state (a re-park, or a cancel that removes the worktree), so a worker
    that lost its lease stops before it, whatever the fork's decision."""
    h = _H(tmp_path, phase)
    h.commits(["docs/a.md"])
    _parked_at(h, phase, decision)
    run_before = h.store.run
    with pytest.raises(runner.LeaseLostError):
        h.drive(_LostLease())
    assert h.host.park_phases == []
    assert h.store.run == run_before and h.store.phases == []
    assert h.store.spawns == [] and h.host.events == []


def test_exhaustion_fork_open_stays_in_its_phase(tmp_path: Path) -> None:
    h = _H(tmp_path, "awaiting_adjudication")
    _parked_at(h, "awaiting_adjudication", None)
    h.drive()
    assert h.host.park_phases == ["awaiting_adjudication"]
    assert h.store.run.phase == "awaiting_adjudication"
    assert h.store.spawns == []
    assert h.host.merge_checkpoint_heads == []


# --- a window holding non-UTF-8 bytes ------------------------------------------------------


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=str(repo), check=True, capture_output=True)
    return out.stdout.decode("ascii").strip()


def test_real_window_with_removed_non_utf8_line_is_reviewed_lossily(tmp_path: Path) -> None:
    """With real git: commit A adds a Latin-1 file, flagged commit B deletes it. The window
    `A..B` carries the raw byte on a removed line; the raw reader decodes it as U+FFFD, so the
    window is staged and reviewed (it once failed the run, when the window was read strictly)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "--initial-branch=main")
    _git(repo, "config", "user.name", "Worker")
    _git(repo, "config", "user.email", "worker@bureau.invalid")
    (repo / "project-context.md").write_text(TAGS, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    base_sha = _git(repo, "rev-parse", "HEAD")
    (repo / "legacy.txt").write_bytes(b"caf\xe9\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "a")
    a_sha = _git(repo, "rev-parse", "HEAD")
    (repo / "legacy.txt").unlink()
    (repo / "src" / "atlas" / "reports").mkdir(parents=True)
    (repo / "src" / "atlas" / "reports" / "summary.py").write_text("X = 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "b")
    head_sha = _git(repo, "rev-parse", "HEAD")

    store, reviewer = _drive_real(tmp_path, repo, base_sha, head_sha, ["APPROVED"])

    assert [s.flagged for s in store.scans] == [False, True]
    (staged,) = reviewer.patches
    assert "-caf\ufffd\n" in staged.decode("utf-8")
    (patch,) = [a for a in store.artifacts if a.name == "unit.patch"]
    assert patch.content_text.encode("utf-8") == staged
    assert (patch.git_base_sha, patch.git_head_sha) == (a_sha, head_sha)
    assert [v.decision for v in store.verdicts] == ["APPROVED"]


def test_real_window_is_staged_raw_whatever_its_diff_attributes(tmp_path: Path) -> None:
    """With real git: flagged commit A adds `pay.py` with S2 lines, then commit B (checked out at
    HEAD) adds `*.py -diff`. The reviewer reads A's added lines as text, never a base85 binary
    patch; `capture_diff` honours the attribute and would stage exactly that."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "--initial-branch=main")
    _git(repo, "config", "user.name", "Worker")
    _git(repo, "config", "user.email", "worker@bureau.invalid")
    (repo / "project-context.md").write_text(TAGS, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    base_sha = _git(repo, "rev-parse", "HEAD")
    (repo / "pay.py").write_text("import stripe\n\nstripe.charge(amount)\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "pay")
    (repo / ".gitattributes").write_text("*.py -diff\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "hide python diffs")
    head_sha = _git(repo, "rev-parse", "HEAD")

    store, reviewer = _drive_real(tmp_path, repo, base_sha, head_sha, ["APPROVED"])

    assert [s.surfaces for s in store.scans] == [("S2",), ()]
    (staged,) = reviewer.patches
    text = staged.decode("utf-8")
    assert "+import stripe\n" in text and "+stripe.charge(amount)\n" in text
    assert "GIT binary patch" not in text and "Binary files" not in text
    (patch,) = [a for a in store.artifacts if a.name == "unit.patch"]
    assert patch.content_text.encode("utf-8") == staged
    assert (patch.git_base_sha, patch.git_head_sha) == (base_sha, head_sha)


def _drive_real(
    tmp_path: Path, repo: Path, base_sha: str, head_sha: str, reviews: Sequence[str]
) -> tuple[_StubStore, _Reviewer]:
    """Drive a `local_gates` run over `repo` with real git and the scripted reviewer."""
    store = _StubStore(
        _run("local_gates", worktree_path=str(repo), base_sha=base_sha, head_sha=head_sha)
    )
    host = _StubHost(store, _StubGit())
    reviewer = _Reviewer(reviews)
    stage_root = tmp_path / "stage"
    stage_root.mkdir()
    real_git = GitWorktreeManager(
        mirrors_root=tmp_path / "mirrors", worktrees_root=tmp_path / "worktrees"
    )
    driver = BureauLiteDriver(
        cast(Store, store),
        GuaranteedSpawnRunner(cast(Store, store), reviewer),
        real_git,
        stage_root,
        cast(BuildHost, host),
    )
    driver.drive(store.run, PROJECT, _Heartbeat())
    return store, reviewer
