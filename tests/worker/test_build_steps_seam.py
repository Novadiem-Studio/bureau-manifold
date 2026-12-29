"""DB-free pins of the `BuildHost` seam on `StepWorker` (D-6, C1b-1).

Each test calls the public delegate a driver will call and pins the default that keeps
`build-review-cold` unchanged. The unedited BRC e2e and spawn-phase tests prove the rest.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest

from bureau.exceptions import GatePairingError, InvalidRequestError
from bureau.models import (
    ArtifactVersion,
    Checkpoint,
    CheckpointOption,
    Command,
    GateRun,
    Project,
    ProjectGate,
    RolePolicyConfig,
    RoutingPolicySnapshot,
    Run,
    SpawnRecord,
    SpawnStatus,
    TokenUsage,
    VerdictRecord,
)
from bureau.providers.base import ProviderResult, SpawnSpec
from bureau.repositories.protocols import Store
from bureau.worker.git_ops import GitWorktreeManager
from bureau.worker.github_delivery import DeliveryTransport
from bureau.worker.runner import StepWorker
from bureau.worker.workflows.build_steps import BuildHost

NOW = datetime(2026, 12, 29, tzinfo=UTC)
HEAD = "a" * 40
BASE = "b" * 40
BRIEF = "Add multiply(a, b) to calc.py."
PROJECT = Project(
    id=1,
    slug="atlas-service",
    github_repo="acme-org/atlas-service",
    default_base_branch="main",
    allow_third_party_review=False,
    ci_covers_full_suite=False,
    gates=(ProjectGate(name="unittest", command="python3 -m unittest"),),
    stack_tags=(),
    created_at=NOW,
)


def _run(phase: str, **overrides: Any) -> Run:
    base = Run(
        id=7,
        slug="20261229-seam",
        project_id=1,
        project_slug="atlas-service",
        campaign_id=None,
        title="Add multiply helper",
        workflow="build-review-cold",
        status="running",
        phase=phase,
        runtime="claude",
        full_tilt=False,
        worktree_path=None,
        branch="bureau/20261229-seam",
        base_sha=BASE,
        head_sha=HEAD,
        issue_number=3,
        pr_number=4,
        created_at=NOW,
        updated_at=NOW,
        closed_at=None,
    )
    return replace(base, **overrides)


def _checkpoint(cp_id: int, **overrides: Any) -> Checkpoint:
    base = Checkpoint(
        id=cp_id,
        run_id=7,
        seq_no=cp_id,
        kind="genuine_fork",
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


def _gate_run(exit_code: int, log_text: str) -> GateRun:
    return GateRun(
        id=11,
        run_id=7,
        checkpoint_id=None,
        mode="local",
        head_sha=HEAD,
        gate_name="unittest",
        exit_code=exit_code,
        duration_ms=5,
        log_text=log_text,
        surfaces=(),
        created_at=NOW,
    )


def _diff_artifact(head_sha: str) -> ArtifactVersion:
    return ArtifactVersion(
        id=9,
        run_id=7,
        kind="diff",
        name="diff.patch",
        version_no=1,
        sha256="0" * 64,
        content_text="diff --git a/calc.py b/calc.py\n",
        git_base_sha=BASE,
        git_head_sha=head_sha,
        created_by_spawn_id=None,
        created_at=NOW,
    )


class _SeamStore:
    """The Store methods the seam paths reach; anything else fails with AttributeError."""

    def __init__(self, run: Run) -> None:
        self.run = run
        self.checkpoints: list[Checkpoint] = []
        self.gate_runs: list[GateRun] = []
        self.artifacts: dict[int, ArtifactVersion] = {}
        self.spawns: list[SpawnRecord] = []
        self.gate_run_reads = 0

    def get_routing_snapshot(self) -> RoutingPolicySnapshot:
        return RoutingPolicySnapshot(
            tier_models={("claude", "standard"): "model-alpha-7", ("claude", "strong"): "opus"},
            roles={
                "mage": RolePolicyConfig(
                    role_key="mage",
                    default_tier="standard",
                    fresh_context_required=False,
                    floor_tier="standard",
                )
            },
            escalation_rungs={},
        )

    def list_commands(self, run_id: int, *, unprocessed_only: bool = False) -> list[Command]:
        return [
            Command(
                id=1,
                run_id=run_id,
                source="mcp",
                kind="dispatch",
                actor="operator",
                body_text=BRIEF,
                processed_at=NOW,
                created_at=NOW,
            )
        ]

    def list_checkpoints(self, run_id: int, *, open_only: bool = False) -> list[Checkpoint]:
        return list(self.checkpoints)

    def create_checkpoint(self, **kwargs: Any) -> Checkpoint:
        cp = _checkpoint(
            100 + len(self.checkpoints),
            kind=kwargs["kind"],
            question=kwargs["question"],
            options=tuple(kwargs.get("options", ())),
            signals=tuple(kwargs.get("signals", ())),
            artifact_version_id=kwargs.get("artifact_version_id"),
        )
        self.checkpoints.append(cp)
        return cp

    def update_run_state(self, run_id: int, **kwargs: Any) -> Run:
        assert run_id == self.run.id
        kwargs.pop("clear_worktree_path", None)
        kwargs.pop("closed", None)
        self.run = replace(self.run, **kwargs)
        return self.run

    def get_artifact(self, run_id: int, *, kind: str, name: str) -> ArtifactVersion | None:
        return next((a for a in self.artifacts.values() if a.name == name), None)

    def get_artifact_by_id(self, artifact_id: int) -> ArtifactVersion | None:
        return self.artifacts.get(artifact_id)

    def list_gate_runs(self, run_id: int, *, head_sha: str | None = None) -> list[GateRun]:
        self.gate_run_reads += 1
        return [g for g in self.gate_runs if head_sha is None or g.head_sha == head_sha]

    def list_verdicts(
        self, run_id: int, *, git_head_sha: str | None = None
    ) -> list[VerdictRecord]:
        return []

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


class _NoSpawnProvider:
    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        raise AssertionError(f"no spawn expected, got {spec.role}")


class _RecordingCoder:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        assert spec.role == "mage"
        self.prompts.append(spec.prompt)
        return ProviderResult(status="complete", output_text="", usage=TokenUsage())


class _StubGit(GitWorktreeManager):
    """A dirty worktree ends the coder pass right after the spawn; pushes are recorded."""

    def __init__(self, tmp_path: Path) -> None:
        super().__init__(mirrors_root=tmp_path / "mirrors", worktrees_root=tmp_path / "worktrees")
        self.pushed: list[tuple[Path, str, str]] = []

    def is_worktree_clean(self, worktree_path: Path) -> bool:
        return False

    def push_branch(self, worktree_path: Path, *, github_repo: str, branch: str) -> None:
        self.pushed.append((worktree_path, github_repo, branch))


class _RecordingDelivery:
    def __init__(self) -> None:
        self.merged: list[dict[str, Any]] = []

    def merge_pr(self, **kwargs: Any) -> None:
        self.merged.append(kwargs)


class _Beat:
    def __init__(self) -> None:
        self.checks = 0

    def assert_active(self) -> None:
        self.checks += 1


class _Harness:
    def __init__(self, tmp_path: Path, run: Run, *, coder: _RecordingCoder | None = None) -> None:
        self.store = _SeamStore(run)
        self.git = _StubGit(tmp_path)
        self.delivery = _RecordingDelivery()
        provider = coder if coder is not None else _NoSpawnProvider()
        # Safe casts: the stubs implement every Store / DeliveryTransport method these paths
        # call; anything else fails loudly with AttributeError.
        self.worker = StepWorker(
            worker_id="worker-seam",
            store=cast(Store, self.store),
            provider=provider,
            git_manager=self.git,
            delivery=cast(DeliveryTransport, self.delivery),
            stage_root=tmp_path,
            lease_seconds=0,
        )


def _coder_prompt(tmp_path: Path, **kwargs: Any) -> str:
    coder = _RecordingCoder()
    h = _Harness(tmp_path, _run("coding", worktree_path=str(tmp_path)), coder=coder)
    _, dirty = h.worker.run_coder_pass(h.store.run, PROJECT, bounce_no=0, **kwargs)
    assert dirty != ""
    assert len(coder.prompts) == 1
    return coder.prompts[0]


def test_step_worker_satisfies_build_host(tmp_path: Path) -> None:
    worker = _Harness(tmp_path, _run("coding")).worker
    host: BuildHost = worker
    assert host is worker


def test_coder_prompt_is_unchanged_without_extra_context(tmp_path: Path) -> None:
    today = f"Task: Add multiply helper\n\nBrief:\n{BRIEF}\n"
    assert _coder_prompt(tmp_path, feedback_notes="") == today
    assert _coder_prompt(tmp_path, feedback_notes="", extra_context="") == today


def test_extra_context_is_appended_after_the_rework_block(tmp_path: Path) -> None:
    prompt = _coder_prompt(
        tmp_path, feedback_notes="Fix failing gate.", extra_context="Phase 2 of 3."
    )
    assert prompt == (
        f"Task: Add multiply helper\n\nBrief:\n{BRIEF}\n"
        "\nRework instructions:\nFix failing gate.\n"
        "\nContext:\nPhase 2 of 3.\n"
    )


def _approved_merge(h: _Harness, *, bound_head: str = HEAD) -> None:
    h.store.artifacts[9] = _diff_artifact(bound_head)
    h.store.checkpoints.append(
        _checkpoint(
            41,
            kind="external_action",
            status="resolved",
            artifact_version_id=9,
            decision_text="approve",
            decided_source="mcp",
            resolved_at=NOW,
        )
    )


def test_default_terminal_check_is_the_pairing_rule(tmp_path: Path) -> None:
    h = _Harness(tmp_path, _run("awaiting_merge_approval"))
    _approved_merge(h)
    # No gate run at HEAD: today's `verify_terminal_pairing` refuses the merge.
    with pytest.raises(GatePairingError, match="missing gate runs"):
        h.worker.handle_merge_decision(h.store.run, PROJECT, heartbeat=_Beat())
    assert h.delivery.merged == []


def test_terminal_check_replaces_only_the_pairing_block(tmp_path: Path) -> None:
    h = _Harness(tmp_path, _run("awaiting_merge_approval"))
    _approved_merge(h)
    seen: list[tuple[Run, Project]] = []
    beat = _Beat()
    h.worker.handle_merge_decision(
        h.store.run,
        PROJECT,
        heartbeat=beat,
        terminal_check=lambda run, project: seen.append((run, project)),
    )
    assert [(r.id, p.slug) for r, p in seen] == [(7, "atlas-service")]
    assert h.store.gate_run_reads == 0
    assert beat.checks == 1
    assert [m["merge_method"] for m in h.delivery.merged] == ["merge"]
    assert (h.store.run.status, h.store.run.phase) == ("complete", "complete")


def test_terminal_check_keeps_the_sha_binding_check(tmp_path: Path) -> None:
    h = _Harness(tmp_path, _run("awaiting_merge_approval"))
    _approved_merge(h, bound_head="c" * 40)
    seen: list[Run] = []
    with pytest.raises(InvalidRequestError, match="does not match current branch HEAD"):
        h.worker.handle_merge_decision(
            h.store.run,
            PROJECT,
            heartbeat=_Beat(),
            terminal_check=lambda run, project: seen.append(run),
        )
    assert seen == []
    assert h.delivery.merged == []


def test_open_fork_parks_at_awaiting_adjudication_by_default(tmp_path: Path) -> None:
    h = _Harness(tmp_path, _run("awaiting_adjudication"))
    h.store.checkpoints.append(_checkpoint(5))
    assert h.worker.handle_adjudication_decision(h.store.run, PROJECT) == (False, "")
    assert (h.store.run.status, h.store.run.phase) == ("awaiting_human", "awaiting_adjudication")


def test_open_fork_parks_at_the_given_park_phase(tmp_path: Path) -> None:
    h = _Harness(tmp_path, _run("awaiting_boundary_adjudication"))
    h.store.checkpoints.append(_checkpoint(5))
    assert h.worker.handle_adjudication_decision(
        h.store.run, PROJECT, park_phase="awaiting_boundary_adjudication"
    ) == (False, "")
    assert (h.store.run.status, h.store.run.phase) == (
        "awaiting_human",
        "awaiting_boundary_adjudication",
    )


def test_latest_failure_feedback_delegates_to_the_worker_step(tmp_path: Path) -> None:
    h = _Harness(tmp_path, _run("coding"))
    h.store.gate_runs.append(_gate_run(1, "AssertionError: 6 != 5"))
    feedback = h.worker.latest_failure_feedback(h.store.run)
    assert feedback == "[unittest] exit 1: AssertionError: 6 != 5"
    assert feedback == h.worker._latest_failure_feedback(h.store.run)


def test_open_merge_checkpoint_pushes_then_parks_for_approval(tmp_path: Path) -> None:
    h = _Harness(tmp_path, _run("cold_review", worktree_path=str(tmp_path)))
    h.store.artifacts[9] = _diff_artifact(HEAD)
    h.worker.open_merge_checkpoint(h.store.run, PROJECT)
    assert h.git.pushed == [(tmp_path, "acme-org/atlas-service", "bureau/20261229-seam")]
    [cp] = h.store.checkpoints
    assert cp.kind == "external_action"
    assert cp.artifact_version_id == 9
    assert cp.question == "Approve merge commit (--merge) for PR #4 at HEAD aaaaaaaa?"
    assert [o.option_key for o in cp.options] == ["approve", "hold"]
    assert cp.options[0] == CheckpointOption(1, "approve", "Approve and merge commit (--merge)")
    assert (h.store.run.status, h.store.run.phase) == ("awaiting_human", "awaiting_merge_approval")
