"""Planning driver, producer half, through `StepWorker.step_once` (run-local AC-4, AC-7, AC-10,
AC-11, AC-17, AC-18).

No database and no real CLI: a stub store with a ticking clock backs `GuaranteedSpawnRunner`, a
scripted provider answers by `(spec.role, spec.phase)`, and a recording Git manager stands in
for the read-only checkout. The stub refuses a `grill` checkpoint and any phase the migration
0005 check would reject, so every test also guards those two rules.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest

from bureau.models import (
    ArtifactKind,
    ArtifactVersion,
    Checkpoint,
    CheckpointKind,
    CheckpointOption,
    Command,
    CommandKind,
    FindingInput,
    FindingRecord,
    LeasedJob,
    Project,
    ReviewMode,
    RolePolicyConfig,
    RoutingPolicySnapshot,
    Run,
    SpawnRecord,
    SpawnStatus,
    TierName,
    TokenUsage,
    VerdictDecision,
    VerdictRecord,
    WorkflowId,
)
from bureau.providers.base import ProviderResult, SpawnSpec
from bureau.repositories.protocols import Store
from bureau.rules import planning
from bureau.rules.ast_preflight import check_spec_plan, format_report
from bureau.rules.planning import ANALIZER_JSON_SCHEMA, ARCHITECT_JSON_SCHEMA, PLANNING_PHASES
from bureau.worker import runner
from bureau.worker.git_ops import GitWorktreeManager
from bureau.worker.github_delivery import DeliveryTransport
from bureau.worker.runner import LeaseLostError, StepWorker

START = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)
# Migration 0005's check on bureau.spawns.phase; the Conductor stamps run.phase on its spawn.
PHASE_KEY = re.compile(r"^[a-z][a-z0-9_]{0,47}$")
SECRET = "REPLY-TEXT-MUST-NOT-LEAK"

SPEC_OK = """# Spec: Atlas usage export

## Requirements

Atlas writes one usage row per tenant each night.

## Acceptance criteria

- **AC-1** One row per tenant.

## Architecture

A pure formatter and one repository method.

## Design-model summary

Rows are keyed by tenant and day.
"""
PLAN_OK = "# Plan\n\n## Phase 1: rows\n\nBuild the row writer for AC-1.\n"
PLAN_UNMAPPED = "# Plan\n\n## Phase 1: rows\n\nBuild the row writer.\n"
UNMAPPED_REPORT = format_report(check_spec_plan(SPEC_OK, PLAN_UNMAPPED))
INTERVIEW_SPEC = "# Spec: Atlas usage export\n\nRATIFIED-INTERVIEW-TEXT\n"
PARSE_ERROR_ARCHITECT = "architect reply is not valid JSON"
PARSE_ERROR_ANALIZER = "analizer reply is not valid JSON"
MALFORMED = f"not json at all {SECRET}"
PROMPTS_OK = "# Prompts\n\n## 01 rows\n\nBuild the row writer for AC-1.\n"


def _architect(spec: str = SPEC_OK, plan: str = PLAN_OK) -> str:
    return json.dumps({"spec_md": spec, "plan_md": plan})


def _analizer(spec: str = SPEC_OK) -> str:
    return json.dumps({"spec_md": spec})


def _triage(workflow: str, globs: Sequence[str] = ("src/atlas/**",)) -> str:
    return json.dumps({"workflow": workflow, "scope_globs": list(globs)})


class _JobDied(BaseException):
    """The process dies mid-job: `step_once` releases the lease and fails nothing."""


class _Clock:
    def __init__(self) -> None:
        self._n = 0

    def tick(self) -> datetime:
        self._n += 1
        return START + timedelta(seconds=self._n)


class _StubStore:
    """Every Store method the planning path and `step_once` reach; nothing else."""

    def __init__(self, run: Run, clock: _Clock) -> None:
        self.clock = clock
        self.run = run
        self.jobs: list[LeasedJob] = [LeasedJob(1, run.id, "worker-stub", START, 1)]
        self.commands: list[Command] = []
        self.checkpoints: list[Checkpoint] = []
        self.artifacts: list[ArtifactVersion] = []
        self.spawns: list[SpawnRecord] = []
        self.scope: list[str] = []
        self.verdicts: list[VerdictRecord] = []
        self.updates: list[dict[str, Any]] = []
        self.completed: list[int] = []
        self.failed: list[str] = []
        self.die_on_checkpoint: CheckpointKind | None = None
        self.die_on_plan_save: int | None = None  # the nth plan.md save dies

    # --- operator actions (what control_plane writes) -------------------------------------------

    def add_command(self, kind: CommandKind, body: str) -> None:
        self.commands.append(
            Command(
                id=len(self.commands) + 1,
                run_id=self.run.id,
                source="mcp",
                kind=kind,
                actor="operator",
                body_text=body,
                processed_at=None,
                created_at=self.clock.tick(),
            )
        )
        # The partial unique index keeps at most one pending job per run.
        if not self.jobs:
            self.jobs.append(LeasedJob(len(self.completed) + 10, self.run.id, "w", START, 1))

    def decide(self, option: str) -> Checkpoint:
        """Resolve the open checkpoint, append its `checkpoint_decide` command, enqueue a job."""
        (idx,) = [i for i, cp in enumerate(self.checkpoints) if cp.status == "open"]
        assert option in {o.option_key for o in self.checkpoints[idx].options}
        self.checkpoints[idx] = replace(
            self.checkpoints[idx],
            status="resolved",
            decision_text=option,
            decided_source="mcp",
            resolved_at=self.clock.tick(),
        )
        self.add_command("checkpoint_decide", option)
        return self.checkpoints[idx]

    def seed_artifact(self, kind: ArtifactKind, name: str, text: str) -> ArtifactVersion:
        return self.save_artifact(run_id=self.run.id, kind=kind, name=name, content_text=text)

    # --- jobs and runs ---------------------------------------------------------------------------

    def reap_expired_leases(self) -> int:
        return 0

    def claim_next_job(self, *, worker_id: str, lease_seconds: int = 300) -> LeasedJob | None:
        return self.jobs.pop(0) if self.jobs else None

    def complete_job(self, job_id: int, **kwargs: Any) -> bool:
        self.completed.append(job_id)
        return True

    def fail_job(self, job_id: int, error_message: str, *, worker_id: str) -> bool:
        self.failed.append(error_message)
        return True

    def release_job_lease(self, job_id: int, *, worker_id: str) -> bool:
        return True

    def get_run_by_id(self, run_id: int) -> Run | None:
        return self.run

    def get_project_by_slug(self, slug: str) -> Project | None:
        return Project(
            id=1,
            slug="atlas-service",
            github_repo="acme-org/atlas-service",
            default_base_branch="main",
            allow_third_party_review=False,
            ci_covers_full_suite=False,
            gates=(),
            stack_tags=(),
            created_at=START,
        )

    def update_run_state(self, run_id: int, **kw: Any) -> Run:
        self.updates.append(kw)
        if kw.get("phase") is not None:
            assert PHASE_KEY.fullmatch(kw["phase"]), kw["phase"]
        changes = {
            k: v
            for k, v in kw.items()
            if v is not None and k not in ("clear_worktree_path", "closed")
        }
        if kw.get("clear_worktree_path"):
            changes["worktree_path"] = None
        if kw.get("closed"):
            changes["closed_at"] = self.clock.tick()
        self.run = replace(self.run, **changes)
        return self.run

    def list_commands(self, run_id: int, *, unprocessed_only: bool = False) -> list[Command]:
        return [c for c in self.commands if not unprocessed_only or c.processed_at is None]

    def mark_commands_processed(self, command_ids: Sequence[int]) -> None:
        self.commands = [
            replace(c, processed_at=self.clock.tick()) if c.id in command_ids else c
            for c in self.commands
        ]

    def get_routing_snapshot(self) -> RoutingPolicySnapshot:
        def role(key: str, tier: TierName) -> RolePolicyConfig:
            return RolePolicyConfig(
                role_key=key, default_tier=tier, fresh_context_required=True, floor_tier=tier
            )

        return RoutingPolicySnapshot(
            tier_models={
                ("claude", "standard"): "sonnet",
                ("claude", "strong"): "opus",
                ("claude", "escalated"): "opus-max",
            },
            roles={
                "conductor": role("conductor", "strong"),
                "analizer": role("analizer", "standard"),
                "architect": role("architect", "strong"),
                "spellwright": role("spellwright", "standard"),
                "cold_reviewer": role("cold_reviewer", "strong"),
            },
            escalation_rungs={("claude", 1): "strong", ("claude", 2): "escalated"},
        )

    # --- spawns ----------------------------------------------------------------------------------

    def start_spawn(self, **kw: Any) -> SpawnRecord:
        assert kw["phase"] is not None and PHASE_KEY.fullmatch(kw["phase"]), kw["phase"]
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
            started_at=self.clock.tick(),
            ended_at=None,
            phase=kw["phase"],
        )
        self.spawns.append(rec)
        return rec

    def finish_spawn(
        self, spawn_id: int, *, status: SpawnStatus, usage: TokenUsage | None = None
    ) -> SpawnRecord:
        idx = spawn_id - 1
        self.spawns[idx] = replace(self.spawns[idx], status=status, ended_at=self.clock.tick())
        return self.spawns[idx]

    def list_spawns(self, run_id: int) -> list[SpawnRecord]:
        return list(self.spawns)

    # --- artifacts, checkpoints, scope ----------------------------------------------------------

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
        nth = 1 + sum(1 for a in self.artifacts if a.name == name)
        if name == "plan.md" and self.die_on_plan_save == nth:
            self.die_on_plan_save = None
            raise _JobDied
        version = ArtifactVersion(
            id=len(self.artifacts) + 100,
            run_id=run_id,
            kind=kind,
            name=name,
            version_no=1 + sum(1 for a in self.artifacts if a.name == name),
            sha256="0" * 64,
            content_text=content_text,
            git_base_sha=git_base_sha,
            git_head_sha=git_head_sha,
            created_by_spawn_id=created_by_spawn_id,
            created_at=self.clock.tick(),
        )
        self.artifacts.append(version)
        return version

    def list_artifacts(self, run_id: int) -> list[ArtifactVersion]:
        return list(self.artifacts)

    def get_artifact_by_id(self, artifact_id: int) -> ArtifactVersion | None:
        return next((a for a in self.artifacts if a.id == artifact_id), None)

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
        assert kind != "grill", "the planning worker never opens a grill checkpoint"
        if kind == self.die_on_checkpoint:
            self.die_on_checkpoint = None
            raise _JobDied
        return self.seed_checkpoint(
            kind=kind,
            question=question,
            options=options,
            signals=signals,
            artifact_version_id=artifact_version_id,
        )

    def seed_checkpoint(
        self,
        *,
        kind: CheckpointKind,
        question: str,
        options: Sequence[CheckpointOption] = (),
        signals: Sequence[int] = (),
        artifact_version_id: int | None = None,
        decision: str | None = None,
    ) -> Checkpoint:
        cp = Checkpoint(
            id=len(self.checkpoints) + 500,
            run_id=self.run.id,
            seq_no=len(self.checkpoints) + 1,
            kind=kind,
            status="resolved" if decision else "open",
            artifact_version_id=artifact_version_id,
            question=question,
            options=tuple(options),
            signals=tuple(signals),
            decision_text=decision,
            decided_source="mcp" if decision else None,
            raised_at=self.clock.tick(),
            resolved_at=self.clock.tick() if decision else None,
        )
        self.checkpoints.append(cp)
        return cp

    def list_checkpoints(self, run_id: int, *, open_only: bool = False) -> list[Checkpoint]:
        return [cp for cp in self.checkpoints if not open_only or cp.status == "open"]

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
        verdict_id = len(self.verdicts) + 900
        now = self.clock.tick()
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
                    created_at=now,
                )
                for n, f in enumerate(findings)
            ),
            created_at=now,
        )
        self.verdicts.append(verdict)
        return verdict

    def list_verdicts(self, run_id: int, *, git_head_sha: str | None = None) -> list[VerdictRecord]:
        return list(self.verdicts)

    def replace_run_scope_paths(self, run_id: int, globs: Sequence[str]) -> list[str]:
        self.scope = list(globs)
        return list(self.scope)

    def list_run_scope_paths(self, run_id: int) -> list[str]:
        return list(self.scope)


Reply = str | ProviderResult | Callable[[SpawnSpec], str]


class _ScriptedProvider:
    """Answers each spawn from a per-`(role, phase)` queue and records every `SpawnSpec`."""

    def __init__(self, script: dict[tuple[str, str], list[Reply]]) -> None:
        self.script = script
        self.specs: list[SpawnSpec] = []

    def add(self, role: str, phase: str, *replies: Reply) -> None:
        self.script.setdefault((role, phase), []).extend(replies)

    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        self.specs.append(spec)
        queue = self.script.get((spec.role, spec.phase or ""), [])
        if not queue:
            raise AssertionError(f"unscripted spawn {spec.role}/{spec.phase}")
        reply = queue.pop(0)
        if isinstance(reply, ProviderResult):
            return reply
        if callable(reply):
            reply = reply(spec)
        return ProviderResult(status="complete", output_text=reply, usage=TokenUsage())

    def prompts(self, role: str) -> list[str]:
        return [s.prompt for s in self.specs if s.role == role]

    def of(self, role: str) -> list[SpawnSpec]:
        return [s for s in self.specs if s.role == role]


class _RecordingGit(GitWorktreeManager):
    def __init__(self, root: Path) -> None:
        super().__init__(mirrors_root=root / "mirrors", worktrees_root=root / "worktrees")
        self.root = root
        self.removed: list[Path] = []

    def create_readonly_checkout(
        self, *, github_repo: str, base_branch: str, run_slug: str
    ) -> tuple[Path, str]:
        path = self.root / "checkouts" / run_slug
        path.mkdir(parents=True, exist_ok=True)
        return path, "b" * 40

    def remove_worktree(self, *, github_repo: str, worktree_path: Path) -> None:
        self.removed.append(worktree_path)


class _Harness:
    def __init__(
        self,
        tmp_path: Path,
        workflow: WorkflowId = "execute-plan",
        *,
        stage_root: Path | None = None,
    ) -> None:
        self.clock = _Clock()
        run = Run(
            id=7,
            slug="20261226-atlas-usage-export",
            project_id=1,
            project_slug="atlas-service",
            campaign_id=None,
            title="Atlas usage export",
            workflow=workflow,
            status="queued",
            phase="queued",
            runtime="claude",
            full_tilt=False,
            worktree_path=None,
            branch=None,
            base_sha=None,
            head_sha=None,
            issue_number=None,
            pr_number=None,
            created_at=self.clock.tick(),
            updated_at=START,
            closed_at=None,
        )
        self.store = _StubStore(run, self.clock)
        self.provider = _ScriptedProvider({})
        self.git = _RecordingGit(tmp_path)
        if stage_root is None:
            stage_root = tmp_path / "stage"
            stage_root.mkdir()
        # Safe casts: the stub implements every Store method these paths call, and planning
        # runs never reach the delivery transport; anything else fails with AttributeError.
        self.worker = StepWorker(
            worker_id="worker-stub",
            store=cast(Store, self.store),
            provider=self.provider,
            git_manager=self.git,
            delivery=cast(DeliveryTransport, object()),
            stage_root=stage_root,
            lease_seconds=0,
        )

    def job(self) -> None:
        assert self.worker.step_once() is True

    @property
    def run(self) -> Run:
        return self.store.run

    def open_checkpoint(self) -> Checkpoint:
        (cp,) = [cp for cp in self.store.checkpoints if cp.status == "open"]
        return cp

    def planning_specs(self) -> list[ArtifactVersion]:
        return [
            a
            for a in self.store.artifacts
            if a.name == "spec.md" and a.created_by_spawn_id is not None
        ]

    def count(self, role: str) -> int:
        return sum(1 for s in self.store.spawns if s.role == role)


def _approving_reviewer(spec: SpawnSpec) -> str:
    """An `APPROVED` cold verdict whose manifest is computed from the staged packet."""
    files = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in spec.cwd.iterdir()
        if p.name != "artifacts.sha256"
    }
    primary = "prompts.md" if spec.phase == "prompts_review" else "spec.md"
    return json.dumps(
        {
            "decision": "APPROVED",
            "diff_sha": files[primary],
            "artifacts_read": files,
            "findings": [],
        }
    )


def _keys(cp: Checkpoint) -> list[str]:
    return [o.option_key for o in cp.options]


def _to_design_model(h: _Harness) -> Checkpoint:
    h.provider.add("conductor", "triage", _triage(h.run.workflow))
    if h.run.workflow == "feature":
        h.provider.add("analizer", "analysis", _analizer())
    h.provider.add("architect", "architecture", _architect())
    h.job()
    assert h.run.phase == "awaiting_design_model"
    return h.open_checkpoint()


# --- rule checks --------------------------------------------------------------------------------


def test_every_planning_phase_matches_the_spawn_phase_check() -> None:
    constants = {v for k, v in vars(planning).items() if k.startswith("PHASE_")}
    assert constants, "the PHASE_* constants moved"
    for phase in constants | set(PLANNING_PHASES):
        assert isinstance(phase, str) and PHASE_KEY.fullmatch(phase), phase


def test_fixtures_pass_and_fail_preflight_as_intended() -> None:
    assert check_spec_plan(SPEC_OK, PLAN_OK) == ()
    assert "AC-1" in UNMAPPED_REPORT and check_spec_plan(SPEC_OK, PLAN_UNMAPPED)


# --- architecture and preflight -----------------------------------------------------------------


def test_unmapped_ac_respawns_the_architect_with_the_report(tmp_path: Path) -> None:
    h = _Harness(tmp_path)
    h.provider.add("conductor", "triage", _triage("execute-plan"))
    h.provider.add(
        "architect", "architecture", _architect(plan=PLAN_UNMAPPED), _architect()
    )
    h.job()

    first, second = h.provider.of("architect")
    assert UNMAPPED_REPORT not in first.prompt
    assert UNMAPPED_REPORT in second.prompt
    for spec in (first, second):
        assert spec.cwd == tmp_path / "checkouts" / h.run.slug
        assert (spec.read_only, spec.isolated) == (True, False)
        assert spec.json_schema == ARCHITECT_JSON_SCHEMA
        assert spec.phase == "architecture"
    assert (second.attempt_no, second.is_rework) == (2, True)
    assert h.count("cold_reviewer") == 0
    # Both rounds saved, the failing one included.
    assert len(h.planning_specs()) == 2
    assert [a.created_by_spawn_id for a in h.store.artifacts] == [2, 2, 3, 3]
    assert h.run.phase == "awaiting_design_model"


# --- triage -------------------------------------------------------------------------------------


def test_triage_globs_are_written_and_listed_in_producer_prompts(tmp_path: Path) -> None:
    h = _Harness(tmp_path, "feature")
    h.provider.add("conductor", "triage", _triage("feature", ["src/atlas/**", "tests/atlas/**"]))
    h.provider.add("analizer", "analysis", _analizer())
    h.provider.add("architect", "architecture", _architect())
    h.job()

    assert h.store.scope == ["src/atlas/**", "tests/atlas/**"]
    (conductor,) = h.provider.of("conductor")
    assert conductor.phase == "triage"
    (analizer,) = h.provider.of("analizer")
    assert analizer.json_schema == ANALIZER_JSON_SCHEMA and analizer.read_only
    for prompt in (analizer.prompt, *h.provider.prompts("architect")):
        assert "`src/atlas/**`" in prompt and "`tests/atlas/**`" in prompt
    assert h.run.base_sha == "b" * 40
    assert h.run.worktree_path == str(tmp_path / "checkouts" / h.run.slug)


def _mismatch(h: _Harness) -> Checkpoint:
    h.provider.add("conductor", "triage", _triage("execute-plan"))
    h.job()
    cp = h.open_checkpoint()
    assert (cp.kind, _keys(cp)) == ("routine", ["keep", "shift"])
    assert (h.run.status, h.run.phase) == ("awaiting_human", "awaiting_triage_decision")
    assert h.store.completed, "the job returns once parked"
    return cp


def test_triage_mismatch_parks_at_routine_and_keep_keeps_the_workflow(tmp_path: Path) -> None:
    h = _Harness(tmp_path, "feature")
    _mismatch(h)
    h.store.decide("keep")
    h.provider.add("analizer", "analysis", _analizer())
    h.provider.add("architect", "architecture", _architect())
    h.job()
    assert h.run.workflow == "feature"
    assert h.count("analizer") == 1
    assert h.run.phase == "awaiting_design_model"


def test_triage_shift_sets_execute_plan_and_skips_the_analizer(tmp_path: Path) -> None:
    h = _Harness(tmp_path, "feature")
    _mismatch(h)
    h.store.decide("shift")
    h.provider.add("architect", "architecture", _architect())
    h.job()
    assert h.run.workflow == "execute-plan"
    assert h.count("analizer") == 0
    assert [s.role for s in h.store.spawns] == ["conductor", "architect"]


# --- design_model -------------------------------------------------------------------------------


def test_design_model_parks_bound_to_the_latest_planning_spec(tmp_path: Path) -> None:
    h = _Harness(tmp_path)
    cp = _to_design_model(h)
    assert cp.kind == "design_model"
    assert _keys(cp) == ["approve", "revise", "cancel"]
    assert cp.artifact_version_id == h.planning_specs()[-1].id
    assert h.count("cold_reviewer") == 0
    assert h.run.status == "awaiting_human"
    assert h.store.completed == [1] and h.store.failed == []


def test_design_model_approve_leaves_the_gate(tmp_path: Path) -> None:
    h = _Harness(tmp_path)
    design = _to_design_model(h)
    spawns_before = len(h.store.spawns)
    h.store.decide("approve")
    h.provider.add("cold_reviewer", "spec_plan_review", _approving_reviewer)
    h.provider.add("spellwright", "prompts", json.dumps({"prompts_md": PROMPTS_OK}))
    h.provider.add("cold_reviewer", "prompts_review", _approving_reviewer)
    h.job()
    assert h.store.failed == []
    after = h.store.spawns[spawns_before:]
    assert (after[0].role, after[0].phase) == ("cold_reviewer", "spec_plan_review")
    assert [s.phase for s in after].count("spec_plan_review") == 1
    first_verdict = h.store.verdicts[0]
    assert first_verdict.review_mode == "spec_plan"
    assert first_verdict.artifact_version_id == design.artifact_version_id


def test_revise_sends_every_note_to_the_next_architect(tmp_path: Path) -> None:
    h = _Harness(tmp_path)
    h.store.add_command("dispatch", "DISPATCH-NOTE keep the CSV columns")
    h.store.add_command("message", "MESSAGE-ONE nightly only")
    first = _to_design_model(h)
    h.store.add_command("message", "MESSAGE-TWO add a tenant filter")
    h.store.decide("revise")
    h.provider.add("architect", "architecture", _architect())
    h.job()

    revised = h.provider.prompts("architect")[-1]
    for note in ("DISPATCH-NOTE", "MESSAGE-ONE", "MESSAGE-TWO"):
        assert note in revised
    second = h.open_checkpoint()
    assert second.kind == "design_model" and second.id != first.id
    assert second.artifact_version_id == h.planning_specs()[-1].id
    assert h.run.phase == "awaiting_design_model"


def test_cancel_removes_the_checkout_and_closes_the_run(tmp_path: Path) -> None:
    h = _Harness(tmp_path)
    _to_design_model(h)
    checkout = h.run.worktree_path
    spawns_before = len(h.store.spawns)
    h.store.decide("cancel")
    h.job()
    assert h.git.removed == [Path(str(checkout))]
    assert h.store.updates[-1] == {
        "status": "cancelled",
        "phase": "cancelled",
        "clear_worktree_path": True,
        "closed": True,
    }
    assert h.run.closed_at is not None and h.run.worktree_path is None
    assert len(h.store.spawns) == spawns_before


def test_cancel_on_a_fork_removes_the_checkout_and_closes_the_run(tmp_path: Path) -> None:
    h = _Harness(tmp_path)
    cp = _to_spec_plan_fork(h)
    assert cp.kind == "genuine_fork"
    checkout = h.run.worktree_path
    spawns_before = len(h.store.spawns)
    h.store.decide("cancel")
    h.job()
    assert h.git.removed == [Path(str(checkout))]
    assert h.store.updates[-1] == {
        "status": "cancelled",
        "phase": "cancelled",
        "clear_worktree_path": True,
        "closed": True,
    }
    assert h.run.closed_at is not None and h.run.worktree_path is None
    assert len(h.store.spawns) == spawns_before


def _to_spec_plan_fork(h: _Harness) -> Checkpoint:
    h.provider.add("conductor", "triage", _triage("execute-plan"))
    h.provider.add("architect", "architecture", MALFORMED, MALFORMED, MALFORMED)
    h.job()
    assert h.run.phase == "awaiting_spec_plan_fork"
    return h.open_checkpoint()


@pytest.mark.parametrize(
    "gate", ["awaiting_design_model", "awaiting_spec_plan_fork", "awaiting_triage_decision"]
)
def test_a_parked_run_given_a_message_reparks_without_spawning(
    gate: str, tmp_path: Path
) -> None:
    h = _Harness(tmp_path, "feature" if gate == "awaiting_triage_decision" else "execute-plan")
    if gate == "awaiting_design_model":
        _to_design_model(h)
    elif gate == "awaiting_spec_plan_fork":
        _to_spec_plan_fork(h)
    else:
        _mismatch(h)
    spawns_before = len(h.store.spawns)
    h.store.add_command("message", "steering while parked")
    h.job()
    assert len(h.store.spawns) == spawns_before
    assert (h.run.status, h.run.phase) == ("awaiting_human", gate)
    assert h.store.updates[-1] == {"status": "awaiting_human"}


# --- bounce window ------------------------------------------------------------------------------


def test_the_window_restarts_at_each_resolved_checkpoint(tmp_path: Path) -> None:
    h = _Harness(tmp_path)
    h.provider.add("conductor", "triage", _triage("execute-plan"))
    bad = _architect(plan=PLAN_UNMAPPED)
    h.provider.add("architect", "architecture", bad, bad, _architect())
    h.job()
    assert h.open_checkpoint().kind == "design_model"
    assert [s.attempt_no for s in h.provider.of("architect")] == [1, 2, 3]
    # bounce_no reaches routing: the third round escalates the strong Architect.
    assert h.provider.of("architect")[2].override_reason == "fixer_escalation_bounce_2"

    h.store.decide("revise")
    h.provider.add("architect", "architecture", _architect())
    h.job()
    fourth = h.provider.of("architect")[-1]
    assert h.count("architect") == 4
    assert (fourth.attempt_no, fourth.is_rework, fourth.override_reason) == (1, False, None)
    assert all(cp.kind == "design_model" for cp in h.store.checkpoints)
    assert h.run.phase == "awaiting_design_model"


# --- interview runs (w1 rule) -------------------------------------------------------------------


def _interview_harness(tmp_path: Path) -> _Harness:
    h = _Harness(tmp_path, "feature")
    v1 = h.store.seed_artifact("spec", "spec.md", INTERVIEW_SPEC)
    h.store.seed_checkpoint(
        kind="grill",
        question="Ratify the spec?",
        artifact_version_id=v1.id,
        decision="approve",
    )
    return h


def test_interview_run_never_passes_or_binds_the_interview_draft(tmp_path: Path) -> None:
    h = _interview_harness(tmp_path)
    v1 = h.store.artifacts[0]
    cp = _to_design_model(h)

    (analizer,) = h.provider.prompts("analizer")
    assert "=== latest spec.md ===\nNone yet: write it from scratch." in analizer
    assert "RATIFIED-INTERVIEW-TEXT" in analizer  # through the brief
    analizer_version, architect_version = h.planning_specs()
    assert analizer_version.version_no == 2 and analizer_version.created_by_spawn_id is not None
    assert cp.artifact_version_id == architect_version.id != v1.id


def test_interview_run_malformed_analizer_opens_an_unbound_analysis_fork(
    tmp_path: Path,
) -> None:
    h = _interview_harness(tmp_path)
    h.provider.add("conductor", "triage", _triage("feature"))
    h.provider.add("analizer", "analysis", MALFORMED, MALFORMED, MALFORMED)
    h.job()
    cp = h.open_checkpoint()
    assert (cp.kind, h.run.phase) == ("genuine_fork", "awaiting_analysis_fork")
    assert cp.artifact_version_id is None


# --- forks --------------------------------------------------------------------------------------


def test_fc4_three_preflight_failures_open_the_spec_plan_fork(tmp_path: Path) -> None:
    h = _Harness(tmp_path)
    h.provider.add("conductor", "triage", _triage("execute-plan"))
    bad = _architect(plan=PLAN_UNMAPPED)
    h.provider.add("architect", "architecture", bad, bad, bad)
    h.job()

    assert h.count("architect") == 3
    cp = h.open_checkpoint()
    assert (cp.kind, h.run.phase) == ("genuine_fork", "awaiting_spec_plan_fork")
    assert _keys(cp) == ["revise", "cancel"] and cp.signals == (7,)
    assert cp.question.startswith("[F-C4]")
    assert cp.artifact_version_id == h.planning_specs()[-1].id

    h.store.decide("revise")
    h.provider.add("architect", "architecture", _architect())
    h.job()
    assert UNMAPPED_REPORT in h.provider.prompts("architect")[-1], "report rebuilt from storage"
    assert h.open_checkpoint().kind == "design_model"
    assert h.run.phase == "awaiting_design_model"


def test_a_passing_third_pair_resumes_at_design_model_not_fc4(tmp_path: Path) -> None:
    h = _Harness(tmp_path)
    h.provider.add("conductor", "triage", _triage("execute-plan"))
    bad = _architect(plan=PLAN_UNMAPPED)
    h.provider.add("architect", "architecture", bad, bad, _architect())
    h.store.die_on_checkpoint = "design_model"
    with pytest.raises(_JobDied):
        h.job()
    assert (h.run.status, h.run.phase) == ("running", "architecture")
    assert h.store.checkpoints == [] and h.store.failed == []

    h.store.jobs.append(LeasedJob(2, h.run.id, "worker-stub", START, 1))
    h.job()
    assert h.count("architect") == 3, "no fourth spawn on resume"
    (cp,) = h.store.checkpoints
    assert (cp.kind, h.run.phase) == ("design_model", "awaiting_design_model")
    assert not cp.question.startswith("[F-C4]")
    assert cp.artifact_version_id == h.planning_specs()[-1].id
    assert h.store.failed == []


def test_a_half_saved_third_pair_is_not_resumed_as_passing(tmp_path: Path) -> None:
    """The job died between the third round's spec.md and plan.md saves: the newest spec with
    the older plan would pass, but that pair was never produced together."""
    h = _Harness(tmp_path)
    h.provider.add("conductor", "triage", _triage("execute-plan"))
    bad_spec = _architect(spec=SPEC_OK.split("## Design-model summary")[0])
    h.provider.add("architect", "architecture", bad_spec, bad_spec, _architect())
    h.store.die_on_plan_save = 3
    with pytest.raises(_JobDied):
        h.job()
    assert [a.name for a in h.store.artifacts][-1] == "spec.md"

    h.store.jobs.append(LeasedJob(2, h.run.id, "worker-stub", START, 1))
    h.job()
    assert h.count("architect") == 3
    cp = h.open_checkpoint()
    assert (cp.kind, h.run.phase) == ("genuine_fork", "awaiting_spec_plan_fork")


def test_fc3_malformed_architect_replies_open_the_spec_plan_fork(tmp_path: Path) -> None:
    h = _Harness(tmp_path)
    cp = _to_spec_plan_fork(h)
    assert cp.kind == "genuine_fork"
    assert _keys(cp) == ["revise", "cancel"] and cp.signals == (7,)
    assert cp.question.startswith("[F-C3]")
    assert cp.artifact_version_id is None
    assert h.store.artifacts == []
    assert h.store.failed == [] and h.run.status == "awaiting_human"


def test_fc3_a_malformed_reply_saves_nothing_and_reworks_with_the_parse_error(
    tmp_path: Path,
) -> None:
    h = _Harness(tmp_path)
    h.provider.add("conductor", "triage", _triage("execute-plan"))
    h.provider.add("architect", "architecture", MALFORMED, _architect())
    h.job()
    first, second = h.provider.prompts("architect")
    assert PARSE_ERROR_ARCHITECT not in first
    assert PARSE_ERROR_ARCHITECT in second
    assert SECRET not in second, "rework notes never carry the reply text"
    assert [a.created_by_spawn_id for a in h.store.artifacts] == [3, 3]


def test_fc3_malformed_analizer_replies_open_the_analysis_fork(tmp_path: Path) -> None:
    h = _Harness(tmp_path, "feature")
    h.provider.add("conductor", "triage", _triage("feature"))
    h.provider.add("analizer", "analysis", MALFORMED, MALFORMED, MALFORMED)
    h.job()
    prompts = h.provider.prompts("analizer")
    assert PARSE_ERROR_ANALIZER in prompts[1] and SECRET not in prompts[1]
    cp = h.open_checkpoint()
    assert (cp.kind, h.run.phase) == ("genuine_fork", "awaiting_analysis_fork")
    assert _keys(cp) == ["revise", "cancel"] and cp.signals == (7,)
    assert cp.question.startswith("[F-C3]")
    assert h.store.artifacts == []


def test_fc5_malformed_triage_replies_open_the_triage_fork(tmp_path: Path) -> None:
    h = _Harness(tmp_path)
    h.provider.add("conductor", "triage", "nope", "{}", MALFORMED)
    h.job()
    assert h.count("conductor") == planning.CONDUCTOR_ATTEMPTS
    cp = h.open_checkpoint()
    assert (cp.kind, h.run.phase) == ("genuine_fork", "awaiting_triage_fork")
    assert _keys(cp) == ["revise", "cancel"] and cp.signals == (7,)
    assert cp.question.startswith("[F-C5]")
    assert h.store.failed == [] and h.run.status == "awaiting_human"


def test_fc5_revise_runs_triage_again(tmp_path: Path) -> None:
    h = _Harness(tmp_path)
    h.provider.add("conductor", "triage", "nope", "{}", MALFORMED)
    h.job()
    assert h.run.phase == "awaiting_triage_fork"
    h.store.decide("revise")
    h.provider.add("conductor", "triage", _triage("execute-plan"))
    h.provider.add("architect", "architecture", _architect())
    h.job()
    conductors = h.provider.of("conductor")
    assert len(conductors) == planning.CONDUCTOR_ATTEMPTS + 1
    assert conductors[-1].phase == "triage"
    assert h.store.scope == ["src/atlas/**"]
    assert h.run.phase == "awaiting_design_model"


def test_analysis_fork_revise_respawns_the_analizer(tmp_path: Path) -> None:
    h = _Harness(tmp_path, "feature")
    h.provider.add("conductor", "triage", _triage("feature"))
    h.provider.add("analizer", "analysis", MALFORMED, MALFORMED, MALFORMED)
    h.job()
    assert h.run.phase == "awaiting_analysis_fork"
    h.store.decide("revise")
    h.provider.add("analizer", "analysis", _analizer())
    h.provider.add("architect", "architecture", _architect())
    h.job()
    analizers = h.provider.of("analizer")
    assert len(analizers) == 4
    assert (analizers[-1].phase, analizers[-1].attempt_no) == ("analysis", 1)
    assert h.count("conductor") == 1
    assert h.run.phase == "awaiting_design_model"


# --- lost lease (the job belongs to another worker now) -----------------------------------------


@pytest.mark.parametrize(
    ("after_spawns", "phase"), [(1, "triage"), (2, "architecture")], ids=["triage", "architect"]
)
def test_a_lease_lost_during_a_spawn_writes_nothing(
    after_spawns: int, phase: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = _Harness(tmp_path)
    h.provider.add("conductor", "triage", _triage("execute-plan"))
    h.provider.add("architect", "architecture", _architect())

    def assert_active(self: object) -> None:
        if len(h.provider.specs) >= after_spawns:
            raise LeaseLostError("lease lost")

    monkeypatch.setattr(runner._LeaseHeartbeat, "assert_active", assert_active)
    h.job()
    assert len(h.provider.specs) == after_spawns
    assert h.run.phase == phase
    assert h.store.artifacts == [] and h.store.checkpoints == []
    if phase == "triage":
        assert h.store.scope == []
    assert h.store.failed == [] and h.store.completed == []


# --- spawns that do not complete fail the run (AC-18, rule: retry ConductorOutputError only) ----


def _assert_failed(h: _Harness) -> None:
    assert len(h.store.failed) == 1
    assert (h.run.status, h.run.phase) == ("failed", "failed")
    assert h.run.closed_at is not None
    assert h.store.checkpoints == []


def test_a_timed_out_architect_spawn_fails_the_run(tmp_path: Path) -> None:
    h = _Harness(tmp_path)
    h.provider.add("conductor", "triage", _triage("execute-plan"))
    h.provider.add(
        "architect",
        "architecture",
        ProviderResult(status="timed_out", output_text="", usage=TokenUsage()),
    )
    h.job()
    _assert_failed(h)
    assert "timed_out" in h.store.failed[0]
    assert h.store.artifacts == []
    assert h.count("architect") == 1


def test_a_failed_conductor_spawn_fails_the_run_without_retry(tmp_path: Path) -> None:
    h = _Harness(tmp_path)
    h.provider.add(
        "conductor", "triage", ProviderResult(status="failed", output_text="", usage=TokenUsage())
    )
    h.job()
    _assert_failed(h)
    assert h.count("conductor") == 1


def test_a_refused_conductor_staging_dir_fails_the_run(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    stage_root = repo / "stage"
    stage_root.mkdir()
    h = _Harness(tmp_path, stage_root=stage_root)
    h.job()
    _assert_failed(h)
    assert "Git tree" in h.store.failed[0]
    assert h.store.spawns == []


# --- scope guards -------------------------------------------------------------------------------


def test_bureau_lite_is_still_refused(tmp_path: Path) -> None:
    h = _Harness(tmp_path, "bureau-lite")
    h.job()
    assert h.store.failed and "Milestone 3" in h.store.failed[0]
    assert h.store.spawns == [] and h.git.removed == []
    assert (h.run.status, h.run.phase) == ("failed", "failed")
