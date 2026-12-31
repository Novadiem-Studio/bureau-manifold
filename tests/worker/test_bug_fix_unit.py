"""`BugFixDriver` against a stub store, git, sandbox and host (run-local AC-9, AC-10).

No database and no real CLI. The Analizer and the cold reviewer go through the real
`GuaranteedSpawnRunner`, backed by a scripted provider that fails the test on any other role or
an unexpected spawn. The repro command runs only through the stub sandbox; the stub git answers
only the clean and HEAD checks, so any other git call fails the test. The stub host's coder pass
raises `_CoderReached` unless coder passes are scripted, so the repro-stage tests stop exactly
where the first coder spawn would happen.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import replace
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
from bureau.rules.bug_fix import (
    REPRO_JSON_SCHEMA,
    ReproSpec,
    coder_repro_context,
    compose_red_green_md,
    parse_repro_md,
    render_repro_md,
)
from bureau.worker.git_ops import DiffSnapshot, GateCommandResult, GitWorktreeManager
from bureau.worker.runner import LeaseLostError
from bureau.worker.sandbox import ExecutionSandbox
from bureau.worker.workflows.bug_fix import (
    ANALIZER_LEFT_TREE,
    GATES_LEFT_TREE,
    NO_DIFF_AT_HEAD,
    NO_GREEN_REPRO,
    NO_RED_REPRO,
    REPRO_LEFT_TREE,
    REVIEW_RULES,
    UNKNOWN_PHASE,
    BugFixDriver,
)
from bureau.worker.workflows.build_steps import BuildHost
from bureau.worker.workflows.planning import Heartbeat

NOW = datetime(2026, 12, 29, tzinfo=UTC)
BASE = "b" * 40
MOVED = "e" * 40
WORKTREE = "/nonexistent/worktree"
CMD = "uv run pytest tests/test_atlas_reports.py::test_summary_totals -x"
EXPECTED = "AssertionError: assert 41 == 42"
RED_LOG = "E   AssertionError: assert 41 == 42\n1 failed in 0.12s\n"
MISSING_FILE_LOG = "ERROR: file or directory not found: tests/test_atlas_new.py\n\nno tests ran\n"
STILL_RED_LOG = "E   AssertionError: assert 41 == 42\n1 failed in 0.10s\n"
GREEN_LOG = "1 passed in 0.11s\n"
TASK_MD = "# Fix report totals\n\nReport totals are off by one.\n"
FINDING = {
    "code": "no-regression-test",
    "severity": "blocker",
    "root_domain": "code",
    "anchor_path": "src/atlas/reports.py",
    "anchor_quote": "return total",
    "summary": "The fix adds no regression test.",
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


def _run(phase: str, **overrides: Any) -> Run:
    base = Run(
        id=9,
        slug="20261229-bugfix",
        project_id=1,
        project_slug="atlas-service",
        campaign_id=None,
        title="Fix report totals",
        workflow="bug-fix",
        status="queued" if phase == "queued" else "running",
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
    return replace(base, **overrides)


def _started(phase: str) -> Run:
    """A run past `setup_delivery`: worktree and starting HEAD recorded."""
    return _run(
        phase,
        worktree_path=WORKTREE,
        branch="fix/5-20261229-bugfix",
        base_sha=BASE,
        head_sha=BASE,
        issue_number=5,
        pr_number=6,
    )


def _reply(command: str = CMD) -> str:
    return json.dumps({"command": command, "expected_failure": EXPECTED, "notes": ""})


class _StubGit:
    """The clean-and-HEAD checks and the review's range read; any other git call raises
    AttributeError."""

    def __init__(self) -> None:
        self.head = BASE
        self.clean = True
        self.checks = 0
        self.range_reads: list[tuple[str, str]] = []

    def is_worktree_clean(self, worktree_path: Path) -> bool:
        assert worktree_path == Path(WORKTREE)
        self.checks += 1
        return self.clean

    def read_head_sha(self, worktree_path: Path) -> str:
        assert worktree_path == Path(WORKTREE)
        return self.head

    def capture_range_diff(self, worktree: Path, *, base_sha: str, head_sha: str) -> DiffSnapshot:
        """The isolated range read the cold review stages; its text differs from any coder-pass
        `diff.patch`, so a review that staged the coder's patch shows."""
        assert worktree == Path(WORKTREE)
        self.range_reads.append((base_sha, head_sha))
        text = f"diff --git a/src/atlas/reports.py b/src/atlas/reports.py\n# isolated {head_sha}\n"
        return DiffSnapshot(base_sha, head_sha, text, "0" * 64, ("src/atlas/reports.py",))


class _StubSandbox:
    """Scripted repro results; each run pops one. `on_run` lets a command dirty the tree."""

    def __init__(self, git: _StubGit) -> None:
        self.git = git
        self.results: list[tuple[int, str]] = []
        self.calls: list[tuple[Path, str, str]] = []
        self.on_run: Callable[[], None] | None = None

    def run_gate(
        self, worktree_path: Path, command: str, *, timeout_seconds: float = 900.0
    ) -> GateCommandResult:
        assert self.results, "no repro run was expected here"
        self.calls.append((worktree_path, command, self.git.head))
        if self.on_run is not None:
            self.on_run()
        exit_code, log_text = self.results.pop(0)
        return GateCommandResult(exit_code=exit_code, duration_ms=25, log_text=log_text)

    def invoke_runtime(self, provider: Any, spec: SpawnSpec) -> ProviderResult:
        raise AssertionError("the repro stage never invokes a runtime through the sandbox")


class _StubStore:
    """The Store methods the driver reaches; anything else fails with AttributeError."""

    def __init__(self, run: Run) -> None:
        self.run = run
        self.spawns: list[SpawnRecord] = []
        self.artifacts: list[ArtifactVersion] = []
        self.gate_runs: list[GateRun] = []
        self.checkpoints: list[Checkpoint] = []
        self.verdicts: list[VerdictRecord] = []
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
        self.run = replace(self.run, **changes)
        return self.run

    def get_routing_snapshot(self) -> RoutingPolicySnapshot:
        return RoutingPolicySnapshot(
            tier_models={("claude", "strong"): "model-alpha-7"},
            roles={
                "analizer": RolePolicyConfig(
                    role_key="analizer",
                    default_tier="strong",
                    fresh_context_required=False,
                    floor_tier="standard",
                ),
                "cold_reviewer": RolePolicyConfig(
                    role_key="cold_reviewer",
                    default_tier="strong",
                    fresh_context_required=True,
                    floor_tier="strong",
                ),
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
            sha256="0" * 64,
            content_text=content_text,
            git_base_sha=git_base_sha,
            git_head_sha=git_head_sha,
            created_by_spawn_id=created_by_spawn_id,
            created_at=NOW,
        )
        self.artifacts.append(art)
        return art

    def get_artifact(
        self, run_id: int, *, kind: ArtifactKind, name: str, version_no: int | None = None
    ) -> ArtifactVersion | None:
        assert version_no is None
        matching = [a for a in self.artifacts if a.kind == kind and a.name == name]
        return matching[-1] if matching else None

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

    def list_verdicts(
        self, run_id: int, *, git_head_sha: str | None = None
    ) -> list[VerdictRecord]:
        return [v for v in self.verdicts if git_head_sha is None or v.git_head_sha == git_head_sha]

    def record_gate_run(
        self,
        *,
        run_id: int,
        mode: str,
        head_sha: str,
        gate_name: str,
        exit_code: int,
        duration_ms: int,
        log_text: str,
        surfaces: Sequence[SurfaceCode] = (),
        checkpoint_id: int | None = None,
    ) -> GateRun:
        assert mode == "local"
        gate = GateRun(
            id=len(self.gate_runs) + 1,
            run_id=run_id,
            checkpoint_id=checkpoint_id,
            mode="local",
            head_sha=head_sha,
            gate_name=gate_name,
            exit_code=exit_code,
            duration_ms=duration_ms,
            log_text=log_text,
            surfaces=tuple(surfaces),
            created_at=NOW,
        )
        self.gate_runs.append(gate)
        return gate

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

    def resolve_latest(self, decision: str) -> None:
        self.checkpoints[-1] = replace(
            self.checkpoints[-1], status="resolved", decision_text=decision, resolved_at=NOW
        )

    def seed_spawn(self, role: str, phase: str) -> None:
        rec = self.start_spawn(
            run_id=self.run.id,
            role=role,
            host="claude",
            configured_model="model-alpha-7",
            actual_model="model-alpha-7",
            attempt_no=1,
            phase=phase,
        )
        self.finish_spawn(rec.id, status="complete")


class _CoderReached(Exception):
    """The stub coder pass was called with no coder pass scripted: the repro stage is over."""


class _StubHost:
    """`BuildHost` over the stub store, mirroring `StepWorker`'s steps.

    Coder passes and gate results are scripted. With no coder pass scripted, `run_coder_pass`
    records its call and raises `_CoderReached` before any `mage` spawn. A scripted `"fix"` pass
    adds a `mage` spawn, moves the stub HEAD to a new commit and saves `diff.patch` there;
    `"dirty"` adds the spawn and reports uncommitted files. Any step not defined here fails."""

    def __init__(self, store: _StubStore, git: _StubGit) -> None:
        self.store = store
        self.git = git
        self.setup_calls = 0
        self.park_phases: list[str] = []
        self.coder_script: list[str] = []
        self.coder_calls: list[tuple[int, str, str]] = []
        self.gate_script: list[bool] = []
        self.gate_calls: list[str] = []
        self.on_gates: Callable[[], None] | None = None
        self.escalations: list[str] = []
        self.merge_checkpoint_heads: list[str | None] = []
        self.merge_decisions: list[Callable[[Run, Project], None] | None] = []

    def count_prior_coder_spawns(self, run_id: int) -> int:
        return sum(1 for s in self.store.spawns if s.role == "mage")

    def latest_failure_feedback(self, run: Run) -> str:
        return "STORED-FAILURE-FEEDBACK"

    def run_coder_pass(
        self,
        run: Run,
        project: Project,
        *,
        bounce_no: int,
        feedback_notes: str,
        extra_context: str = "",
    ) -> tuple[Run, str]:
        self.coder_calls.append((bounce_no, feedback_notes, extra_context))
        if not self.coder_script:
            raise _CoderReached()
        self.store.seed_spawn("mage", "coding")
        if self.coder_script.pop(0) == "dirty":
            return run, "uncommitted or untracked files remain in worktree"
        head = f"{len(self.coder_calls):x}" * 40
        self.git.head = head
        self.store.save_artifact(
            run_id=run.id,
            kind="diff",
            name="diff.patch",
            content_text=f"diff --git a/src/atlas/reports.py b/src/atlas/reports.py\n# {head}\n",
            git_base_sha=BASE,
            git_head_sha=head,
        )
        return (
            self.store.update_run_state(
                run.id, status="running", phase="local_gates", head_sha=head
            ),
            "",
        )

    def run_local_gates(self, run: Run, project: Project) -> tuple[bool, str]:
        assert self.gate_script, "no gate run was expected here"
        self.gate_calls.append(self.git.head)
        ok = self.gate_script.pop(0)
        self.store.record_gate_run(
            run_id=run.id,
            mode="local",
            head_sha=self.git.head,
            gate_name="git-diff-check",
            exit_code=0 if ok else 2,
            duration_ms=5,
            log_text="" if ok else "src/atlas/reports.py:3: trailing whitespace.",
        )
        if self.on_gates is not None:
            self.on_gates()
        return ok, "" if ok else "[git-diff-check] exit 2: trailing whitespace"

    def cold_task_markdown(self, run: Run) -> str:
        return TASK_MD

    def park_for_human_escalation(self, run: Run, *, question: str) -> None:
        self.escalations.append(question)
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

    def open_merge_checkpoint(self, run: Run, project: Project) -> None:
        self.merge_checkpoint_heads.append(run.head_sha)
        diff = self.store.get_artifact(run.id, kind="diff", name="diff.patch")
        self.open_checkpoint(
            run,
            kind="external_action",
            question="Approve merge?",
            artifact_version_id=diff.id if diff is not None else None,
            status="awaiting_human",
            phase="awaiting_merge_approval",
        )

    def handle_merge_decision(
        self,
        run: Run,
        project: Project,
        *,
        heartbeat: Heartbeat,
        terminal_check: Callable[[Run, Project], None] | None = None,
    ) -> None:
        self.merge_decisions.append(terminal_check)

    def setup_delivery(self, run: Run, project: Project) -> Run:
        self.setup_calls += 1
        return self.store.update_run_state(
            run.id,
            status="running",
            phase="coding",
            worktree_path=WORKTREE,
            branch="fix/5-20261229-bugfix",
            base_sha=BASE,
            head_sha=BASE,
            issue_number=5,
            pr_number=6,
        )

    def handle_adjudication_decision(
        self, run: Run, project: Project, *, park_phase: str = "awaiting_adjudication"
    ) -> tuple[bool, str]:
        self.park_phases.append(park_phase)
        latest = [cp for cp in self.store.checkpoints if cp.kind == "genuine_fork"][-1]
        if latest.status == "open":
            self.store.update_run_state(run.id, status="awaiting_human", phase=park_phase)
            return False, ""
        if latest.decision_text == "cancel":
            self.store.update_run_state(run.id, status="cancelled", phase="cancelled")
            return False, ""
        return True, "ADJUDICATION-FEEDBACK"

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

    def latest_task_brief(self, run_id: int) -> str:
        return "Report totals are off by one."

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"the bug-fix driver must not reach host.{name}")


class _Analizer:
    """Scripted Analizer and cold reviewer: each Analizer spawn pops one reply, each review one
    decision (its packet files are kept by name); any other role or extra spawn fails."""

    def __init__(self, replies: Sequence[str] = ()) -> None:
        self.replies = list(replies)
        self.specs: list[SpawnSpec] = []
        self.on_invoke: Callable[[], None] | None = None
        self.reviews: list[str] = []
        self.packets: list[dict[str, str]] = []

    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        if spec.role == "cold_reviewer":
            return self._review(spec)
        assert spec.role == "analizer", f"unexpected spawn {spec.role}"
        assert self.replies, "no Analizer spawn was expected here"
        self.specs.append(spec)
        if self.on_invoke is not None:
            self.on_invoke()
        return ProviderResult(
            status="complete", output_text=self.replies.pop(0), usage=TokenUsage(turns=1)
        )

    def _review(self, spec: SpawnSpec) -> ProviderResult:
        assert spec.isolated is True and spec.read_only is True
        assert self.reviews, "no cold review was expected here"
        decision = self.reviews.pop(0)
        self.packets.append(
            {p.name: p.read_text(encoding="utf-8") for p in spec.cwd.iterdir()}
        )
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
    def __init__(self, tmp_path: Path, run: Run) -> None:
        self.git = _StubGit()
        self.store = _StubStore(run)
        self.host = _StubHost(self.store, self.git)
        self.sandbox = _StubSandbox(self.git)
        self.analizer = _Analizer()
        stage_root = tmp_path / "stage"
        stage_root.mkdir()
        store = cast(Store, self.store)
        self.driver = BugFixDriver(
            store,
            GuaranteedSpawnRunner(store, self.analizer),
            cast(GitWorktreeManager, self.git),
            cast(ExecutionSandbox, self.sandbox),
            stage_root,
            cast(BuildHost, self.host),
        )

    def script(self, *rounds: tuple[int, str] | str) -> None:
        """Each round is a repro result `(exit, log)` after a valid reply, or a raw reply that
        is malformed (no repro run follows it)."""
        for r in rounds:
            if isinstance(r, str):
                self.analizer.replies.append(r)
            else:
                self.analizer.replies.append(_reply())
                self.sandbox.results.append(r)

    def drive(self, heartbeat: Heartbeat | None = None, project: Project = PROJECT) -> None:
        self.driver.drive(self.store.run, project, heartbeat or _Heartbeat())

    def drive_to_coder(self) -> None:
        """Drive until the first coder pass would spawn; the run then reads `coding`."""
        with pytest.raises(_CoderReached):
            self.drive()
        assert self.store.run.phase == "coding"

    def roles(self) -> list[str]:
        return [s.role for s in self.store.spawns]

    def seed_red(self) -> None:
        """A finished repro stage: `repro.md` saved and a red `repro` run at the starting HEAD."""
        self.store.save_artifact(
            run_id=self.store.run.id,
            kind="repro",
            name="repro.md",
            content_text=render_repro_md(
                ReproSpec(command=CMD, expected_failure=EXPECTED, notes="")
            ),
        )
        self.store.record_gate_run(
            run_id=self.store.run.id,
            mode="local",
            head_sha=BASE,
            gate_name="repro",
            exit_code=1,
            duration_ms=25,
            log_text=RED_LOG,
        )

    def fix_script(
        self,
        coder: Sequence[str],
        gates: Sequence[bool] = (),
        repro: Sequence[tuple[int, str]] = (),
        reviews: Sequence[str] = (),
    ) -> None:
        self.host.coder_script.extend(coder)
        self.host.gate_script.extend(gates)
        self.sandbox.results.extend(repro)
        self.analizer.reviews.extend(reviews)


def _done(h: _H) -> None:
    """Every scripted reply and repro result was used, and no coder ever spawned."""
    assert h.analizer.replies == [] and h.sandbox.results == []
    assert "mage" not in h.roles()


def _fix_done(h: _H) -> None:
    """Every scripted coder pass, gate result, repro result and review was used."""
    assert h.host.coder_script == [] and h.host.gate_script == []
    assert h.sandbox.results == [] and h.analizer.reviews == []


# --- construction and phase guards ------------------------------------------------------------


class _Untouchable:
    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"constructor touched {name}")


def test_constructor_makes_no_store_or_git_call(tmp_path: Path) -> None:
    nothing = cast(Any, _Untouchable())
    BugFixDriver(nothing, nothing, nothing, nothing, tmp_path, nothing)


@pytest.mark.parametrize(
    "phase", ["risk_scan", "phase_gates", "code_review", "triage", "complete"]
)
def test_unknown_phase_refuses_without_spawn(tmp_path: Path, phase: str) -> None:
    h = _H(tmp_path, _started(phase))
    with pytest.raises(InvalidRequestError, match=UNKNOWN_PHASE):
        h.drive()
    assert h.store.spawns == [] and h.store.phases == [] and h.host.setup_calls == 0
    assert h.host.coder_calls == []


def test_coding_without_a_red_repro_goes_back_to_repro(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("coding"))
    h.script((1, RED_LOG))
    h.drive_to_coder()
    # The Analizer ran first; the coder pass was reached only after the red run.
    assert h.store.phases == ["repro", "coding"]
    assert h.roles() == ["analizer"]
    assert len(h.host.coder_calls) == 1
    _done(h)


@pytest.mark.parametrize("phase", ["local_gates", "cold_review"])
def test_later_fix_phase_without_a_red_repro_fails(tmp_path: Path, phase: str) -> None:
    h = _H(tmp_path, _started(phase))
    with pytest.raises(BureauError, match=NO_RED_REPRO):
        h.drive()
    assert h.store.spawns == [] and h.store.phases == [] and h.host.coder_calls == []


# --- red path ---------------------------------------------------------------------------------


def test_queued_reaches_a_red_repro_then_coding(tmp_path: Path) -> None:
    h = _H(tmp_path, _run("queued"))
    h.script((1, RED_LOG))
    h.drive_to_coder()

    assert h.host.setup_calls == 1
    assert h.store.phases == ["coding", "repro", "coding"]
    [spec] = h.analizer.specs
    assert (spec.role, spec.read_only, spec.isolated, spec.phase) == (
        "analizer",
        True,
        False,
        "repro",
    )
    assert spec.json_schema == REPRO_JSON_SCHEMA
    assert spec.cwd == Path(WORKTREE)
    assert (spec.configured_model, spec.actual_model) == ("model-alpha-7", "model-alpha-7")
    assert (spec.attempt_no, spec.is_rework) == (1, False)
    assert "Report totals are off by one." in spec.prompt
    assert "None: this is the first round." in spec.prompt

    [art] = h.store.artifacts
    assert (art.kind, art.name, art.created_by_spawn_id) == ("repro", "repro.md", 1)
    assert parse_repro_md(art.content_text) == ReproSpec(
        command=CMD, expected_failure=EXPECTED, notes=""
    )
    # The command runs only through the sandbox, in the worktree, at the starting HEAD.
    assert h.sandbox.calls == [(Path(WORKTREE), CMD, BASE)]
    [gate] = h.store.gate_runs
    assert (gate.gate_name, gate.head_sha, gate.exit_code, gate.log_text) == (
        "repro",
        BASE,
        1,
        RED_LOG,
    )
    assert h.store.run.phase == "coding" and h.store.checkpoints == []
    # The same step goes on to the coder pass, which carries the saved repro.
    [(bounce_no, feedback, extra)] = h.host.coder_calls
    assert (bounce_no, feedback) == (0, "")
    assert extra == coder_repro_context(art.content_text)
    _done(h)


def test_resume_in_repro_skips_delivery(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("repro"))
    h.script((1, RED_LOG))
    h.drive_to_coder()
    assert h.host.setup_calls == 0
    assert h.store.phases == ["coding"]
    _done(h)


def test_resume_in_repro_with_a_recorded_red_goes_to_coding(tmp_path: Path) -> None:
    """The restart after the red run was recorded but before `coding` was written: no new
    Analizer, no new repro run; the tree is checked again first."""
    h = _H(tmp_path, _started("repro"))
    h.seed_red()
    h.drive_to_coder()
    assert h.store.spawns == [] and h.sandbox.calls == []
    assert h.store.phases == ["coding"]
    assert h.git.checks == 1
    [(_bounce, _feedback, extra)] = h.host.coder_calls
    assert extra == coder_repro_context(h.store.artifacts[0].content_text)


def test_resume_in_repro_with_a_recorded_red_rechecks_the_tree(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("repro"))
    h.seed_red()
    h.git.clean = False
    with pytest.raises(BureauError, match=REPRO_LEFT_TREE):
        h.drive()
    assert h.store.phases == [] and h.host.coder_calls == [] and h.store.spawns == []


def test_resume_in_repro_without_repro_md_asks_the_analizer(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("repro"))
    h.seed_red()
    h.store.artifacts.clear()
    h.script((1, RED_LOG))
    h.drive_to_coder()
    assert h.roles() == ["analizer"]
    _done(h)


# --- bounces ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("exit_code", "reason"),
    [(0, "passed"), (124, "timed out"), (127, "command could not run")],
)
def test_not_red_exit_bounces_the_analizer(tmp_path: Path, exit_code: int, reason: str) -> None:
    log = "HEAD-OF-LOG " + "x" * 600 + " TAIL-OF-LOG"
    h = _H(tmp_path, _started("repro"))
    h.script((exit_code, log), (1, RED_LOG))
    h.drive_to_coder()

    first, second = h.analizer.specs
    assert (second.attempt_no, second.is_rework) == (2, True)
    assert f"{reason} (exit {exit_code})" in second.prompt
    assert log[-500:] in second.prompt
    assert "HEAD-OF-LOG" not in second.prompt
    assert [g.exit_code for g in h.store.gate_runs] == [exit_code, 1]
    assert h.store.run.phase == "coding"
    _done(h)


def test_missing_test_file_bounces_not_red(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("repro"))
    h.analizer.replies = [_reply("uv run pytest tests/test_atlas_new.py"), _reply()]
    h.sandbox.results = [(4, MISSING_FILE_LOG), (1, RED_LOG)]
    h.drive_to_coder()

    second = h.analizer.specs[1]
    assert "collection, usage or import error (exit 4)" in second.prompt
    assert [g.exit_code for g in h.store.gate_runs] == [4, 1]
    _done(h)


def test_malformed_reply_gets_the_same_bounded_rework(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("repro"))
    h.script("not json at all", (1, RED_LOG))
    h.drive_to_coder()

    second = h.analizer.specs[1]
    assert "analizer reply is not valid JSON" in second.prompt
    assert "not json at all" not in second.prompt
    # The malformed reply saved nothing and ran nothing.
    assert len(h.store.artifacts) == 1 and len(h.sandbox.calls) == 1
    _done(h)


def test_exhaustion_parks_at_the_repro_fork_and_stays_while_open(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("repro"))
    h.script((0, "1 passed"), "not json", (124, "timeout"))
    h.drive()

    assert h.roles() == ["analizer"] * 3
    [cp] = h.store.checkpoints
    assert cp.kind == "genuine_fork" and cp.status == "open"
    assert [o.option_key for o in cp.options] == ["retry", "cancel"]
    assert "3 Analizer attempt(s)" in cp.question and "timed out" in cp.question
    assert (h.store.run.status, h.store.run.phase) == (
        "awaiting_human",
        "awaiting_repro_adjudication",
    )
    _done(h)

    h.drive()  # still open: re-park, no spawn
    assert h.host.park_phases == ["awaiting_repro_adjudication"]
    assert h.store.run.phase == "awaiting_repro_adjudication"
    assert len(h.store.spawns) == 3 and len(h.store.checkpoints) == 1


def test_retry_resumes_at_repro_with_a_fresh_budget(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("repro"))
    h.script((0, "1 passed"), (0, "1 passed"), (127, "sh: 1: uvx: not found"))
    h.drive()
    h.store.resolve_latest("retry")

    # Fresh budget: 3 prior + 1 + 2 = 6 spawns before the next fork.
    h.script((0, "1 passed"), (0, "1 passed"), (0, "1 passed"))
    h.drive()
    assert h.host.park_phases == ["awaiting_repro_adjudication"]
    assert h.roles() == ["analizer"] * 6
    retry_spec = h.analizer.specs[3]
    # Rebuilt from the latest repro gate run, never the handler's coder feedback.
    assert "command could not run (exit 127)" in retry_spec.prompt
    assert "sh: 1: uvx: not found" in retry_spec.prompt
    assert "ADJUDICATION-FEEDBACK" not in retry_spec.prompt
    assert (retry_spec.attempt_no, retry_spec.is_rework) == (4, True)
    assert len(h.store.checkpoints) == 2
    assert h.store.run.phase == "awaiting_repro_adjudication"
    _done(h)


def test_retry_then_red_reaches_coding(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("repro"))
    h.script((0, "1 passed"), (0, "1 passed"), (0, "1 passed"))
    h.drive()
    h.store.resolve_latest("retry")
    h.script((1, RED_LOG))
    h.drive_to_coder()
    assert h.store.phases[-2:] == ["repro", "coding"]
    _done(h)


def test_cancel_closes_without_a_spawn(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("repro"))
    h.script((0, "1 passed"), (0, "1 passed"), (0, "1 passed"))
    h.drive()
    h.store.resolve_latest("cancel")
    h.drive()
    assert h.store.run.phase == "cancelled" and len(h.store.spawns) == 3


# --- worktree checks --------------------------------------------------------------------------


@pytest.mark.parametrize("change", ["dirty", "moved"])
def test_analizer_that_touches_the_worktree_fails_the_run(tmp_path: Path, change: str) -> None:
    h = _H(tmp_path, _started("repro"))
    h.analizer.replies = [_reply()]

    def touch() -> None:
        if change == "dirty":
            h.git.clean = False
        else:
            h.git.head = MOVED

    h.analizer.on_invoke = touch
    with pytest.raises(BureauError, match=ANALIZER_LEFT_TREE):
        h.drive()
    assert h.store.artifacts == [] and h.sandbox.calls == [] and h.store.gate_runs == []
    assert h.store.run.phase == "repro"


def test_analizer_that_dirties_the_tree_fails_even_on_a_malformed_reply(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("repro"))
    h.analizer.replies = ["not json"]
    h.analizer.on_invoke = lambda: setattr(h.git, "clean", False)
    with pytest.raises(BureauError, match=ANALIZER_LEFT_TREE):
        h.drive()
    assert len(h.store.spawns) == 1


@pytest.mark.parametrize("change", ["dirty", "moved"])
@pytest.mark.parametrize(("exit_code", "log"), [(1, RED_LOG), (0, "1 passed")])
def test_repro_run_that_touches_the_worktree_fails_the_run(
    tmp_path: Path, change: str, exit_code: int, log: str
) -> None:
    h = _H(tmp_path, _started("repro"))
    h.script((exit_code, log))

    def touch() -> None:
        if change == "dirty":
            h.git.clean = False
        else:
            h.git.head = MOVED

    h.sandbox.on_run = touch
    with pytest.raises(BureauError, match=REPRO_LEFT_TREE):
        h.drive()
    # The evidence is recorded at the starting HEAD; the run never reaches `coding`.
    [gate] = h.store.gate_runs
    assert gate.head_sha == BASE
    assert h.store.run.phase == "repro" and "coding" not in h.store.phases
    assert len(h.store.spawns) == 1


# --- lease ------------------------------------------------------------------------------------


class _DyingHeartbeat:
    """Passes its first `alive_calls` checks, then raises like a lost lease."""

    def __init__(self, alive_calls: int) -> None:
        self.alive_calls = alive_calls
        self.calls = 0

    def assert_active(self) -> None:
        self.calls += 1
        if self.calls > self.alive_calls:
            raise LeaseLostError("worker test-worker lost lease on job 1")


@pytest.mark.parametrize(
    ("alive_calls", "setups", "spawns", "artifacts", "repro_runs", "gate_runs", "phases"),
    [
        (0, 0, 0, 0, 0, 0, []),  # before delivery
        (1, 1, 0, 0, 0, 0, ["coding"]),  # delivery outlasted the lease: no `repro` write
        (2, 1, 0, 0, 0, 0, ["coding", "repro"]),  # before the spawn
        (3, 1, 1, 0, 0, 0, ["coding", "repro"]),  # during the spawn: nothing saved
        (4, 1, 1, 0, 0, 0, ["coding", "repro"]),  # before the artifact
        (5, 1, 1, 1, 1, 0, ["coding", "repro"]),  # during the repro run: no gate run
        (6, 1, 1, 1, 1, 1, ["coding", "repro"]),  # before the `coding` write
        (7, 1, 1, 1, 1, 1, ["coding", "repro", "coding"]),  # `coding` written, no coder pass
    ],
)
def test_lost_lease_stops_before_the_next_write(
    tmp_path: Path,
    alive_calls: int,
    setups: int,
    spawns: int,
    artifacts: int,
    repro_runs: int,
    gate_runs: int,
    phases: list[str],
) -> None:
    h = _H(tmp_path, _run("queued"))
    h.script((1, RED_LOG))
    with pytest.raises(LeaseLostError):
        h.drive(_DyingHeartbeat(alive_calls))
    assert h.host.setup_calls == setups
    assert len(h.store.spawns) == spawns
    assert len(h.store.artifacts) == artifacts
    assert len(h.sandbox.calls) == repro_runs
    assert len(h.store.gate_runs) == gate_runs
    assert h.store.phases == phases
    # The coder pass is never reached while the lease is gone.
    assert h.host.coder_calls == []


def test_lost_lease_before_the_fork_opens_no_checkpoint(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("repro"))
    h.script((0, "1 passed"), (0, "1 passed"), (0, "1 passed"))
    store = h.store

    class _DiesAtFork:
        def assert_active(self) -> None:
            if len(store.gate_runs) == 3:
                raise LeaseLostError("worker test-worker lost lease on job 1")

    with pytest.raises(LeaseLostError):
        h.drive(_DiesAtFork())
    assert len(h.store.gate_runs) == 3 and h.store.checkpoints == []
    assert h.store.run.phase == "repro"


@pytest.mark.parametrize(("alive_calls", "handler_calls"), [(0, 0), (1, 1)])
def test_lost_lease_at_the_repro_fork_writes_nothing(
    tmp_path: Path, alive_calls: int, handler_calls: int
) -> None:
    """Lost before the adjudication handler: the handler never runs. Lost after it: no
    `repro` phase is written and nothing spawns."""
    h = _H(tmp_path, _started("repro"))
    h.script((0, "1 passed"), (0, "1 passed"), (0, "1 passed"))
    h.drive()
    h.store.resolve_latest("retry")
    phases_before = list(h.store.phases)
    with pytest.raises(LeaseLostError):
        h.drive(_DyingHeartbeat(alive_calls))
    assert len(h.host.park_phases) == handler_calls
    assert h.store.phases == phases_before and len(h.store.spawns) == 3


# --- fix stage (AC-10) --------------------------------------------------------------------------

H1 = "1" * 40
H2 = "2" * 40
H3 = "3" * 40


def _at_coding(tmp_path: Path) -> _H:
    """A run whose repro stage is done: red `repro` run at the starting HEAD, phase `coding`."""
    h = _H(tmp_path, _started("coding"))
    h.seed_red()
    return h


def _repro_runs(h: _H) -> list[tuple[str, int]]:
    return [(g.head_sha, g.exit_code) for g in h.store.gate_runs if g.gate_name == "repro"]


def _red_green(green_sha: str, green_log: str = GREEN_LOG) -> str:
    return compose_red_green_md(
        command=CMD,
        expected_failure=EXPECTED,
        red_sha=BASE,
        red_exit=1,
        red_log=RED_LOG,
        green_sha=green_sha,
        green_exit=0,
        green_log=green_log,
    )


def test_fix_stage_reaches_the_merge_checkpoint(tmp_path: Path) -> None:
    h = _at_coding(tmp_path)
    h.fix_script(["fix"], gates=[True], repro=[(0, GREEN_LOG)], reviews=["APPROVED"])
    h.drive()

    assert h.store.phases == ["local_gates", "cold_review", "awaiting_merge_approval"]
    [(bounce_no, feedback, extra)] = h.host.coder_calls
    assert (bounce_no, feedback) == (0, "")
    assert extra == coder_repro_context(h.store.artifacts[0].content_text)
    # Project gates, then the repro, both at the coder's commit; the repro only via the sandbox.
    assert h.host.gate_calls == [H1]
    assert h.sandbox.calls == [(Path(WORKTREE), CMD, H1)]
    assert [g.gate_name for g in h.store.gate_runs if g.head_sha == H1] == [
        "git-diff-check",
        "repro",
    ]
    assert _repro_runs(h) == [(BASE, 1), (H1, 0)]
    assert h.git.checks == 2  # gate leftovers, then repro leftovers

    [packet] = h.analizer.packets
    assert set(packet) == {"artifacts.sha256", "diff.patch", "task.md", "repro.md", "red_green.md"}
    diff = h.store.get_artifact(9, kind="diff", name="diff.patch")
    assert diff is not None and diff.git_head_sha == H1
    # The reviewer read the isolated range read (base..HEAD), saved as a new `diff.patch`
    # version at HEAD, not the coder pass's patch.
    assert h.git.range_reads == [(BASE, H1)]
    assert "# isolated " in packet["diff.patch"]
    assert (diff.version_no, diff.git_base_sha) == (2, BASE)
    assert packet["diff.patch"] == diff.content_text
    assert packet["repro.md"] == h.store.artifacts[0].content_text
    assert packet["task.md"] == f"{TASK_MD}\n{REVIEW_RULES}"
    assert packet["red_green.md"] == _red_green(H1)

    [review] = [s for s in h.store.spawns if s.role == "cold_reviewer"]
    assert review.phase == "cold_review"
    [verdict] = h.store.verdicts
    assert (verdict.review_mode, verdict.decision, verdict.git_head_sha) == (
        "build_diff",
        "APPROVED",
        H1,
    )
    assert verdict.artifact_version_id == diff.id
    assert h.host.merge_checkpoint_heads == [H1]
    [merge_cp] = h.store.checkpoints
    assert merge_cp.kind == "external_action" and merge_cp.artifact_version_id == diff.id
    _fix_done(h)


@pytest.mark.parametrize(
    ("exit_code", "log"),
    [(1, STILL_RED_LOG), (124, "timed out after 900s"), (4, MISSING_FILE_LOG)],
)
def test_repro_not_green_at_head_bounces_and_evidence_keeps_the_start(
    tmp_path: Path, exit_code: int, log: str
) -> None:
    """Green is exit 0 exactly. After a bounce, `red_green.md` still pairs the red run at the
    starting HEAD with the green run at the new HEAD, never the failed run in between."""
    h = _at_coding(tmp_path)
    h.fix_script(
        ["fix", "fix"],
        gates=[True, True],
        repro=[(exit_code, log), (0, GREEN_LOG)],
        reviews=["APPROVED"],
    )
    h.drive()

    first, second = h.host.coder_calls
    assert (first[0], second[0]) == (0, 1)
    assert f"The repro command still fails at HEAD (exit {exit_code})." in second[1]
    assert log[-500:] in second[1]
    assert "Fix failing local gate(s)" not in second[1]
    assert first[2] == second[2]  # the repro context rides every pass
    assert h.store.phases == [
        "local_gates",
        "coding",
        "local_gates",
        "cold_review",
        "awaiting_merge_approval",
    ]
    assert _repro_runs(h) == [(BASE, 1), (H1, exit_code), (H2, 0)]
    [packet] = h.analizer.packets
    assert packet["red_green.md"] == _red_green(H2)
    assert H1 not in packet["red_green.md"]
    assert h.host.merge_checkpoint_heads == [H2]
    _fix_done(h)


def test_red_gate_bounces_with_the_gate_log(tmp_path: Path) -> None:
    h = _at_coding(tmp_path)
    h.fix_script(
        ["fix", "fix"],
        gates=[False, True],
        repro=[(0, GREEN_LOG), (0, GREEN_LOG)],
        reviews=["APPROVED"],
    )
    h.drive()
    second = h.host.coder_calls[1]
    assert second[1] == "Fix failing local gate(s):\n[git-diff-check] exit 2: trailing whitespace"
    # The repro still ran (and was recorded) at the commit whose gates failed.
    assert _repro_runs(h) == [(BASE, 1), (H1, 0), (H2, 0)]
    assert h.host.merge_checkpoint_heads == [H2]
    _fix_done(h)


def test_dirty_coder_pass_bounces(tmp_path: Path) -> None:
    h = _at_coding(tmp_path)
    h.fix_script(["dirty", "fix"], gates=[True], repro=[(0, GREEN_LOG)], reviews=["APPROVED"])
    h.drive()
    second = h.host.coder_calls[1]
    assert second[1].startswith("Fix uncommitted working-tree state:\n")
    assert h.host.gate_calls == [H2]
    _fix_done(h)


def test_blocked_review_bounces_with_findings(tmp_path: Path) -> None:
    h = _at_coding(tmp_path)
    h.fix_script(
        ["fix", "fix"],
        gates=[True, True],
        repro=[(0, GREEN_LOG), (0, GREEN_LOG)],
        reviews=["BLOCKED", "APPROVED"],
    )
    h.drive()
    second = h.host.coder_calls[1]
    assert second[1].startswith("Address Cold Challenger blocker(s):\n")
    assert "[no-regression-test] (blocker) src/atlas/reports.py" in second[1]
    assert [(v.decision, v.git_head_sha) for v in h.store.verdicts] == [
        ("BLOCKED", H1),
        ("APPROVED", H2),
    ]
    assert h.host.merge_checkpoint_heads == [H2]
    _fix_done(h)


def test_still_red_exhausts_the_coder_budget_then_retry_resets_it(tmp_path: Path) -> None:
    h = _at_coding(tmp_path)
    h.fix_script(["fix"] * 3, gates=[True] * 3, repro=[(1, STILL_RED_LOG)] * 3)
    h.drive()

    assert h.host.escalations == [
        f"Local gates or the repro failed at HEAD {H3[:8]} after 3 coder attempt(s)."
        " Retry or cancel?"
    ]
    assert (h.store.run.status, h.store.run.phase) == ("awaiting_human", "awaiting_adjudication")
    assert h.analizer.packets == [] and h.host.merge_checkpoint_heads == []
    _fix_done(h)

    h.drive()  # still open: re-park, no spawn
    assert h.host.park_phases == ["awaiting_adjudication"]
    assert len(h.host.coder_calls) == 3

    h.store.resolve_latest("retry")
    h.fix_script(["fix"], gates=[True], repro=[(0, GREEN_LOG)], reviews=["APPROVED"])
    h.drive()
    fourth = h.host.coder_calls[3]
    assert (fourth[0], fourth[1]) == (3, "ADJUDICATION-FEEDBACK")
    assert h.store.run.phase == "awaiting_merge_approval"
    assert h.host.merge_checkpoint_heads == ["4" * 40]
    _fix_done(h)


def test_retry_resets_the_coder_budget_to_a_full_three_passes(tmp_path: Path) -> None:
    """After `retry` the budget is the prior passes plus three: two more bounces (still red,
    then a red gate) do not park, and the third pass reaches the merge checkpoint."""
    h = _at_coding(tmp_path)
    h.fix_script(["fix"] * 3, gates=[True] * 3, repro=[(1, STILL_RED_LOG)] * 3)
    h.drive()
    assert len(h.host.escalations) == 1
    _fix_done(h)

    h.store.resolve_latest("retry")
    h.fix_script(
        ["fix"] * 3,
        gates=[True, False, True],
        repro=[(1, STILL_RED_LOG), (0, GREEN_LOG), (0, GREEN_LOG)],
        reviews=["APPROVED"],
    )
    before = len(h.store.phases)
    h.drive()

    fourth, fifth, sixth = h.host.coder_calls[3:]
    assert (fourth[0], fifth[0], sixth[0]) == (3, 4, 5)
    assert "The repro command still fails at HEAD (exit 1)." in fifth[1]
    assert sixth[1] == "Fix failing local gate(s):\n[git-diff-check] exit 2: trailing whitespace"
    # No second escalation and no park between the post-retry passes.
    assert len(h.host.escalations) == 1
    assert [cp.kind for cp in h.store.checkpoints] == ["genuine_fork", "external_action"]
    assert h.store.phases[before:] == [
        "coding",
        "local_gates",
        "coding",
        "local_gates",
        "coding",
        "local_gates",
        "cold_review",
        "awaiting_merge_approval",
    ]
    assert (h.store.run.status, h.store.run.phase) == ("awaiting_human", "awaiting_merge_approval")
    assert h.host.merge_checkpoint_heads == ["6" * 40]
    _fix_done(h)


def test_adjudication_cancel_spawns_nothing(tmp_path: Path) -> None:
    h = _at_coding(tmp_path)
    h.fix_script(["fix"] * 3, gates=[True] * 3, repro=[(1, STILL_RED_LOG)] * 3)
    h.drive()
    h.store.resolve_latest("cancel")
    h.drive()
    assert h.store.run.phase == "cancelled" and len(h.host.coder_calls) == 3


@pytest.mark.parametrize("change", ["dirty", "moved"])
def test_gate_leftovers_fail_the_run(tmp_path: Path, change: str) -> None:
    h = _at_coding(tmp_path)
    h.fix_script(["fix"], gates=[True])

    def touch() -> None:
        if change == "dirty":
            h.git.clean = False
        else:
            h.git.head = MOVED

    h.host.on_gates = touch
    with pytest.raises(BureauError, match=GATES_LEFT_TREE):
        h.drive()
    # Blamed on the gates: the repro never ran at HEAD.
    assert h.sandbox.calls == [] and _repro_runs(h) == [(BASE, 1)]
    assert h.store.run.phase == "local_gates" and h.analizer.packets == []


@pytest.mark.parametrize("change", ["dirty", "moved"])
@pytest.mark.parametrize(("exit_code", "log"), [(0, GREEN_LOG), (1, STILL_RED_LOG)])
def test_repro_leftovers_at_head_fail_the_run(
    tmp_path: Path, change: str, exit_code: int, log: str
) -> None:
    h = _at_coding(tmp_path)
    h.fix_script(["fix"], gates=[True], repro=[(exit_code, log)])

    def touch() -> None:
        if change == "dirty":
            h.git.clean = False
        else:
            h.git.head = MOVED

    h.sandbox.on_run = touch
    with pytest.raises(BureauError, match=REPRO_LEFT_TREE):
        h.drive()
    # The run is recorded at the coder's commit; nothing is reviewed and no coder reruns.
    assert _repro_runs(h) == [(BASE, 1), (H1, exit_code)]
    assert h.store.run.phase == "local_gates" and h.analizer.packets == []
    assert len(h.host.coder_calls) == 1


def _past_coder(h: _H) -> None:
    """The coder pass already committed `H1` and saved `diff.patch` there."""
    h.git.head = H1
    h.store.save_artifact(
        run_id=h.store.run.id,
        kind="diff",
        name="diff.patch",
        content_text="diff --git a/src/atlas/reports.py b/src/atlas/reports.py\n",
        git_base_sha=BASE,
        git_head_sha=H1,
    )
    h.store.seed_spawn("mage", "coding")
    h.store.run = replace(h.store.run, head_sha=H1)


def test_resume_in_local_gates_runs_no_coder(tmp_path: Path) -> None:
    h = _at_coding(tmp_path)
    _past_coder(h)
    h.store.run = replace(h.store.run, phase="local_gates")
    h.fix_script([], gates=[True], repro=[(0, GREEN_LOG)], reviews=["APPROVED"])
    h.drive()
    assert h.host.coder_calls == []
    assert h.store.phases == ["cold_review", "awaiting_merge_approval"]
    _fix_done(h)


def test_resume_in_cold_review_reviews_only(tmp_path: Path) -> None:
    h = _at_coding(tmp_path)
    _past_coder(h)
    h.store.record_gate_run(
        run_id=h.store.run.id,
        mode="local",
        head_sha=H1,
        gate_name="repro",
        exit_code=0,
        duration_ms=25,
        log_text=GREEN_LOG,
    )
    h.store.run = replace(h.store.run, phase="cold_review")
    h.fix_script([], reviews=["APPROVED"])
    h.drive()
    assert h.host.coder_calls == [] and h.host.gate_calls == [] and h.sandbox.calls == []
    [packet] = h.analizer.packets
    assert packet["red_green.md"] == _red_green(H1)
    assert h.store.phases == ["awaiting_merge_approval"]
    _fix_done(h)


def _resume_in_cold_review(h: _H, *, repro_exit: int, diff_head: str) -> None:
    """Past the coder at `H1`: one `repro` run at `H1` and `diff.patch` saved at `diff_head`."""
    h.git.head = H1
    h.store.seed_spawn("mage", "coding")
    h.store.save_artifact(
        run_id=h.store.run.id,
        kind="diff",
        name="diff.patch",
        content_text="diff --git a/src/atlas/reports.py b/src/atlas/reports.py\n",
        git_base_sha=BASE,
        git_head_sha=diff_head,
    )
    h.store.record_gate_run(
        run_id=h.store.run.id,
        mode="local",
        head_sha=H1,
        gate_name="repro",
        exit_code=repro_exit,
        duration_ms=25,
        log_text=GREEN_LOG if repro_exit == 0 else STILL_RED_LOG,
    )
    h.store.run = replace(h.store.run, phase="cold_review", head_sha=H1)


def test_resume_in_cold_review_without_a_green_repro_at_head_fails(tmp_path: Path) -> None:
    h = _at_coding(tmp_path)
    _resume_in_cold_review(h, repro_exit=1, diff_head=H1)
    with pytest.raises(BureauError, match=f"^{re.escape(NO_GREEN_REPRO)}$"):
        h.drive()
    assert "cold_reviewer" not in h.roles() and h.store.verdicts == []
    assert h.host.coder_calls == [] and h.sandbox.calls == [] and h.store.phases == []


def test_resume_in_cold_review_with_a_diff_not_at_head_fails(tmp_path: Path) -> None:
    h = _at_coding(tmp_path)
    _resume_in_cold_review(h, repro_exit=0, diff_head=MOVED)
    with pytest.raises(BureauError, match=f"^{re.escape(NO_DIFF_AT_HEAD)}$"):
        h.drive()
    assert "cold_reviewer" not in h.roles() and h.store.verdicts == []
    assert h.host.coder_calls == [] and h.sandbox.calls == [] and h.store.phases == []


def test_resume_in_coding_with_prior_passes_uses_stored_feedback(tmp_path: Path) -> None:
    h = _at_coding(tmp_path)
    h.store.seed_spawn("mage", "coding")
    with pytest.raises(_CoderReached):
        h.drive()
    [(bounce_no, feedback, _extra)] = h.host.coder_calls
    assert (bounce_no, feedback) == (1, "STORED-FAILURE-FEEDBACK")


def test_merge_phase_hands_the_terminal_check_to_the_host(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("awaiting_merge_approval"))
    h.drive()
    assert h.host.merge_decisions == [h.driver.terminal_check]
    assert h.store.spawns == [] and h.store.phases == []


# --- terminal check (AC-10) ---------------------------------------------------------------------


def _paired(
    h: _H, gates: dict[str, int], *, verdict: VerdictDecision | None = "APPROVED"
) -> Run:
    """Gate runs (name -> exit) and, unless `verdict` is None, a `build_diff` verdict at H1."""
    for name, exit_code in gates.items():
        h.store.record_gate_run(
            run_id=h.store.run.id,
            mode="local",
            head_sha=H1,
            gate_name=name,
            exit_code=exit_code,
            duration_ms=5,
            log_text="",
        )
    if verdict is not None:
        h.store.record_verdict(
            run_id=h.store.run.id,
            spawn_id=1,
            review_mode="build_diff",
            decision=verdict,
            git_head_sha=H1,
        )
    return replace(h.store.run, head_sha=H1, phase="awaiting_merge_approval")


def test_terminal_check_without_repro_at_head_refuses(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("awaiting_merge_approval"))
    run = _paired(h, {"git-diff-check": 0})
    with pytest.raises(GatePairingError, match=r"missing gate runs at HEAD 11111111: \['repro'\]"):
        h.driver.terminal_check(run, PROJECT)


def test_terminal_check_with_a_red_repro_at_head_refuses(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("awaiting_merge_approval"))
    run = _paired(h, {"git-diff-check": 0, "repro": 1})
    with pytest.raises(GatePairingError, match=r"failing gates at HEAD 11111111: \['repro'\]"):
        h.driver.terminal_check(run, PROJECT)


def test_terminal_check_names_git_diff_check_when_there_are_no_gates(tmp_path: Path) -> None:
    """With no project gates the list is `git-diff-check` + `repro`, never the any-green rule."""
    h = _H(tmp_path, _started("awaiting_merge_approval"))
    run = _paired(h, {"repro": 0})
    with pytest.raises(GatePairingError, match=r"\['git-diff-check'\]"):
        h.driver.terminal_check(run, PROJECT)


def test_terminal_check_requires_the_project_gates(tmp_path: Path) -> None:
    project = replace(PROJECT, gates=(ProjectGate(name="tests", command="uv run pytest"),))
    h = _H(tmp_path, _started("awaiting_merge_approval"))
    run = _paired(h, {"git-diff-check": 0, "repro": 0})
    with pytest.raises(GatePairingError, match=r"\['tests'\]"):
        h.driver.terminal_check(run, project)
    _paired(h, {"tests": 0}, verdict=None)
    h.driver.terminal_check(run, project)


def test_terminal_check_requires_a_passing_verdict_at_head(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("awaiting_merge_approval"))
    run = _paired(h, {"git-diff-check": 0, "repro": 0}, verdict=None)
    with pytest.raises(GatePairingError, match="missing cold review verdict"):
        h.driver.terminal_check(run, PROJECT)
    _paired(h, {}, verdict="APPROVED")
    h.driver.terminal_check(run, PROJECT)


# --- fix-stage lease ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("alive_calls", "coder", "gates", "repro_runs", "head_runs", "phases", "reviews", "verdicts"),
    [
        (0, 0, 0, 0, 0, [], 0, 0),  # before the loop
        (1, 0, 0, 0, 0, [], 0, 0),  # before the coder pass
        (2, 1, 0, 0, 0, ["local_gates"], 0, 0),  # during the coder pass
        (3, 1, 0, 0, 0, ["local_gates"], 0, 0),  # before the gates
        (4, 1, 1, 0, 0, ["local_gates"], 0, 0),  # during the gates: no repro run
        (5, 1, 1, 1, 0, ["local_gates"], 0, 0),  # during the repro run: not recorded
        (6, 1, 1, 1, 1, ["local_gates"], 0, 0),  # before the `cold_review` write
        (7, 1, 1, 1, 1, ["local_gates", "cold_review"], 0, 0),  # before the review
        (8, 1, 1, 1, 1, ["local_gates", "cold_review"], 1, 0),  # during it: no verdict
        (9, 1, 1, 1, 1, ["local_gates", "cold_review"], 1, 1),  # before the merge checkpoint
    ],
)
def test_lost_lease_in_the_fix_stage_stops_before_the_next_write(
    tmp_path: Path,
    alive_calls: int,
    coder: int,
    gates: int,
    repro_runs: int,
    head_runs: int,
    phases: list[str],
    reviews: int,
    verdicts: int,
) -> None:
    h = _at_coding(tmp_path)
    h.fix_script(["fix"], gates=[True], repro=[(0, GREEN_LOG)], reviews=["APPROVED"])
    with pytest.raises(LeaseLostError):
        h.drive(_DyingHeartbeat(alive_calls))
    assert len(h.host.coder_calls) == coder
    assert len(h.host.gate_calls) == gates
    assert len(h.sandbox.calls) == repro_runs
    assert len([r for r in _repro_runs(h) if r[0] == H1]) == head_runs
    assert h.store.phases == phases
    assert len(h.analizer.packets) == reviews
    assert len(h.store.verdicts) == verdicts
    assert h.host.merge_checkpoint_heads == [] and h.store.checkpoints == []


def test_lost_lease_before_the_bounce_write_and_the_coder_park(tmp_path: Path) -> None:
    # One still-red round is six checks; the seventh guards the `coding` write.
    h = _at_coding(tmp_path)
    h.fix_script(["fix"], gates=[True], repro=[(1, STILL_RED_LOG)])
    with pytest.raises(LeaseLostError):
        h.drive(_DyingHeartbeat(6))
    assert h.store.phases == ["local_gates"]

    # Three rounds: two bounces of seven checks, six more, then the check before the park.
    park_dir = tmp_path / "park"
    park_dir.mkdir()
    h = _at_coding(park_dir)
    h.fix_script(["fix"] * 3, gates=[True] * 3, repro=[(1, STILL_RED_LOG)] * 3)
    with pytest.raises(LeaseLostError):
        h.drive(_DyingHeartbeat(20))
    assert len(h.host.coder_calls) == 3
    assert h.host.escalations == [] and h.store.checkpoints == []
    assert h.store.run.phase == "local_gates"


def test_lost_lease_before_the_resume_shortcut_writes_nothing(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("repro"))
    h.seed_red()
    with pytest.raises(LeaseLostError):
        h.drive(_DyingHeartbeat(0))
    assert h.store.phases == [] and h.host.coder_calls == [] and h.git.checks == 1


def test_lost_lease_before_going_back_to_repro_writes_nothing(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("coding"))
    with pytest.raises(LeaseLostError):
        h.drive(_DyingHeartbeat(0))
    assert h.store.phases == [] and h.store.spawns == [] and h.host.coder_calls == []


def test_lost_lease_before_the_merge_handler(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("awaiting_merge_approval"))
    with pytest.raises(LeaseLostError):
        h.drive(_DyingHeartbeat(0))
    assert h.host.merge_decisions == []


@pytest.mark.parametrize(("alive_calls", "handler_calls"), [(0, 0), (1, 1)])
def test_lost_lease_at_the_coder_fork_writes_nothing(
    tmp_path: Path, alive_calls: int, handler_calls: int
) -> None:
    h = _at_coding(tmp_path)
    h.fix_script(["fix"] * 3, gates=[True] * 3, repro=[(1, STILL_RED_LOG)] * 3)
    h.drive()
    h.store.resolve_latest("retry")
    phases_before = list(h.store.phases)
    with pytest.raises(LeaseLostError):
        h.drive(_DyingHeartbeat(alive_calls))
    assert len(h.host.park_phases) == handler_calls
    assert h.store.phases == phases_before and len(h.host.coder_calls) == 3
