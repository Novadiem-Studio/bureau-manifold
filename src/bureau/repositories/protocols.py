"""Repository protocol boundary (novadiem-engineering Rule 15).

Only `src/bureau/repositories/` imports `psycopg` or writes SQL; higher layers depend on `Store`.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal, Protocol

from bureau.models import (
    ArtifactKind,
    ArtifactVersion,
    Checkpoint,
    CheckpointKind,
    CheckpointOption,
    Command,
    CommandKind,
    CommandSource,
    DecidedSource,
    FindingInput,
    GateRun,
    LeasedJob,
    Project,
    ProjectGate,
    ReviewMode,
    RoutingPolicySnapshot,
    Run,
    RunStatus,
    RuntimeId,
    SpawnRecord,
    SpawnStatus,
    SurfaceCode,
    TokenUsage,
    VerdictDecision,
    VerdictRecord,
    WorkflowId,
)


class Store(Protocol):
    def close(self) -> None: ...

    # Projects
    def upsert_project(
        self,
        *,
        slug: str,
        github_repo: str,
        default_base_branch: str = "main",
        allow_third_party_review: bool = False,
        ci_covers_full_suite: bool = False,
        gates: Sequence[ProjectGate] = (),
        stack_tags: Sequence[str] = (),
    ) -> Project: ...

    def get_project_by_slug(self, slug: str) -> Project | None: ...

    def list_projects(self, limit: int = 50) -> list[Project]: ...

    # Routing policies
    def get_routing_snapshot(self) -> RoutingPolicySnapshot: ...

    # Runs
    def create_run(
        self,
        *,
        slug: str,
        project_id: int,
        title: str,
        workflow: WorkflowId,
        runtime: RuntimeId = "claude",
        full_tilt: bool = False,
        issue_number: int | None = None,
        initial_prompt: str = "",
        source: CommandSource = "mcp",
        actor: str = "operator",
        enqueue: bool = True,
    ) -> Run: ...

    def get_run_by_slug(self, slug: str) -> Run | None: ...

    def get_run_by_id(self, run_id: int) -> Run | None: ...

    def list_runs(
        self,
        *,
        status: RunStatus | None = None,
        project_slug: str | None = None,
        limit: int = 50,
    ) -> list[Run]: ...

    def update_run_state(
        self,
        run_id: int,
        *,
        status: RunStatus | None = None,
        phase: str | None = None,
        workflow: WorkflowId | None = None,
        full_tilt: bool | None = None,
        worktree_path: str | None = None,
        clear_worktree_path: bool = False,
        branch: str | None = None,
        base_sha: str | None = None,
        head_sha: str | None = None,
        issue_number: int | None = None,
        pr_number: int | None = None,
        closed: bool = False,
    ) -> Run: ...

    # Commands & burst-and-park job queue
    def append_command(
        self,
        *,
        run_id: int,
        source: CommandSource,
        kind: CommandKind,
        body_text: str,
        actor: str = "operator",
        enqueue: bool = True,
    ) -> Command: ...

    def list_commands(self, run_id: int, *, unprocessed_only: bool = False) -> list[Command]: ...

    def mark_commands_processed(self, command_ids: Sequence[int]) -> None: ...

    def enqueue_job(self, run_id: int) -> bool: ...

    def claim_next_job(self, *, worker_id: str, lease_seconds: int = 300) -> LeasedJob | None: ...

    def renew_job_lease(self, job_id: int, *, worker_id: str, lease_seconds: int = 300) -> bool: ...

    def release_job_lease(self, job_id: int, *, worker_id: str) -> bool: ...

    def complete_job(self, job_id: int, *, worker_id: str) -> bool: ...

    def fail_job(self, job_id: int, error_message: str, *, worker_id: str) -> bool: ...

    def reap_expired_leases(self) -> int: ...

    # Spawns (token & lifecycle accounting)
    def start_spawn(
        self,
        *,
        run_id: int,
        role: str,
        host: str,
        configured_model: str,
        actual_model: str,
        attempt_no: int,
        override_reason: str | None = None,
        is_rework: bool = False,
    ) -> SpawnRecord: ...

    def finish_spawn(
        self,
        spawn_id: int,
        *,
        status: SpawnStatus,
        usage: TokenUsage | None = None,
    ) -> SpawnRecord: ...

    def terminate_open_spawns(self, run_id: int) -> int: ...

    def list_spawns(self, run_id: int) -> list[SpawnRecord]: ...

    # Immutable artifacts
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
    ) -> ArtifactVersion: ...

    def get_artifact(
        self,
        run_id: int,
        *,
        kind: ArtifactKind,
        name: str,
        version_no: int | None = None,
    ) -> ArtifactVersion | None: ...

    def get_artifact_by_id(self, artifact_id: int) -> ArtifactVersion | None: ...

    def list_artifacts(self, run_id: int) -> list[ArtifactVersion]: ...

    # Checkpoints
    def create_checkpoint(
        self,
        *,
        run_id: int,
        kind: CheckpointKind,
        question: str,
        options: Sequence[CheckpointOption] = (),
        signals: Sequence[int] = (),
        artifact_version_id: int | None = None,
    ) -> Checkpoint: ...

    def list_checkpoints(self, run_id: int, *, open_only: bool = False) -> list[Checkpoint]: ...

    def decide_checkpoint(
        self,
        checkpoint_id: int,
        *,
        decision_text: str,
        source: DecidedSource,
        actor: str = "operator",
        enqueue: bool = True,
    ) -> tuple[Checkpoint, bool]: ...

    # Gate runs & Verdicts
    def record_gate_run(
        self,
        *,
        run_id: int,
        mode: Literal["local", "ci"],
        head_sha: str,
        gate_name: str,
        exit_code: int,
        duration_ms: int,
        log_text: str,
        surfaces: Sequence[SurfaceCode] = (),
        checkpoint_id: int | None = None,
    ) -> GateRun: ...

    def list_gate_runs(self, run_id: int, *, head_sha: str | None = None) -> list[GateRun]: ...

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
    ) -> VerdictRecord: ...

    def list_verdicts(
        self, run_id: int, *, git_head_sha: str | None = None
    ) -> list[VerdictRecord]: ...
