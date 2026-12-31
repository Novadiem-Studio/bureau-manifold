"""Repository protocol boundary (novadiem-engineering Rule 15).

Only `src/bureau/repositories/` imports `psycopg` or writes SQL; higher layers depend on `Store`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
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
    CommitScan,
    DecidedSource,
    FindingInput,
    FindingRecord,
    GateRun,
    HealthProbe,
    LeasedJob,
    OpsSnapshot,
    ProbeOutcome,
    Project,
    ProjectGate,
    ReviewMode,
    RoutingPolicySnapshot,
    Run,
    RunDecision,
    RunStatus,
    RuntimeId,
    RunTokenTotals,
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
        branch: str | None = None,
        pr_number: int | None = None,
    ) -> Run:
        """Insert a queued run and its dispatch command. For `code-review`, `branch` /
        `pr_number` name the reviewed target, never a branch or PR the run owns."""
        ...

    def create_interview_run(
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
    ) -> Run:
        """Insert an `awaiting_human/interview` run and its dispatch command; never enqueues."""
        ...

    def upsert_run_decisions(
        self,
        run_id: int,
        *,
        decisions: Mapping[str, str],
        turn_text: str,
        source: CommandSource,
        actor: str,
        require_run_phase: str,
    ) -> list[RunDecision]:
        """Upsert slots plus one `interview_turn` command under the run lock; returns every
        decision the run now holds, ordered by id. `WrongPhaseError` writes nothing."""
        ...

    def list_run_decisions(self, run_id: int) -> list[RunDecision]: ...

    def cancel_intake_run(
        self,
        run_id: int,
        *,
        intake_phases: AbstractSet[str],
        source: CommandSource,
        actor: str,
    ) -> Run | None:
        """Cancel a run still in an intake phase (one transaction, run lock first); `None`
        and no write when the run's phase is outside `intake_phases`. Never enqueues."""
        ...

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
        delivery_key: str | None = None,
    ) -> Command:
        """When set, the key is claimed first in the same transaction; a key already claimed
        raises `DuplicateDeliveryError` and writes nothing."""
        ...

    def list_commands(self, run_id: int, *, unprocessed_only: bool = False) -> list[Command]: ...

    def mark_commands_processed(self, command_ids: Sequence[int]) -> None: ...

    def enqueue_job(self, run_id: int) -> bool: ...

    def claim_next_job(self, *, worker_id: str, lease_seconds: int = 300) -> LeasedJob | None: ...

    def renew_job_lease(self, job_id: int, *, worker_id: str, lease_seconds: int = 300) -> bool: ...

    def release_job_lease(self, job_id: int, *, worker_id: str) -> bool: ...

    def complete_job(
        self, job_id: int, *, worker_id: str, requeue_unprocessed: bool = True
    ) -> bool: ...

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
        phase: str | None = None,
    ) -> SpawnRecord: ...

    def finish_spawn(
        self,
        spawn_id: int,
        *,
        status: SpawnStatus,
        usage: TokenUsage | None = None,
        actual_model: str | None = None,
    ) -> SpawnRecord: ...

    def terminate_open_spawns(self, run_id: int) -> int: ...

    def list_spawns(self, run_id: int) -> list[SpawnRecord]: ...

    def get_run_token_totals(self, run_id: int) -> RunTokenTotals:
        """Sum of the five token columns over every spawn of the run (any status, null as 0)
        and the Conductor's part of it; a run with no spawns gives `(0, 0)`."""
        ...

    # Health probes & ops telemetry
    def upsert_health_probe(
        self,
        *,
        slug: str,
        display_name: str,
        target_url: str,
        expected_status: int,
        enabled: bool,
    ) -> HealthProbe:
        """Insert or update by slug. An update that changes `target_url` or `expected_status`
        clears the latest result (`last_*`); one that changes only `display_name` or `enabled`
        keeps it."""
        ...

    def list_health_probes(
        self, *, enabled_only: bool = False, limit: int = 200
    ) -> list[HealthProbe]: ...

    def delete_health_probe(self, slug: str) -> bool: ...

    def record_probe_result(
        self,
        probe_id: int,
        *,
        checked_url: str,
        checked_expected_status: int,
        outcome: ProbeOutcome,
        status: int | None,
        latency_ms: int | None,
        error_class: str | None,
    ) -> None:
        """Write the latest result. A no-op when the probe was deleted mid-run, or when its
        `target_url` / `expected_status` no longer match what was checked (edited mid-run)."""
        ...

    def get_ops_snapshot(self) -> OpsSnapshot: ...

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

    def open_ratification_checkpoint(
        self,
        run_id: int,
        *,
        artifact_kind: ArtifactKind,
        artifact_name: str,
        content_text: str,
        checkpoint_kind: CheckpointKind,
        question: str,
        options: Sequence[CheckpointOption],
        require_run_phase: str,
        set_run_phase: str,
    ) -> tuple[ArtifactVersion, Checkpoint]:
        """Save the artifact, open a checkpoint bound to it and move the run phase, atomically."""
        ...

    def list_checkpoints(self, run_id: int, *, open_only: bool = False) -> list[Checkpoint]: ...

    def get_checkpoint(self, checkpoint_id: int) -> Checkpoint | None: ...

    def decide_checkpoint(
        self,
        checkpoint_id: int,
        *,
        decision_text: str,
        source: DecidedSource,
        actor: str = "operator",
        enqueue: bool = True,
        require_run_phase: str | None = None,
        set_run_status: RunStatus | None = None,
        set_run_phase: str | None = None,
        delivery_key: str | None = None,
    ) -> tuple[Checkpoint, bool]:
        """Locks the run row, then the checkpoint. A non-open checkpoint returns `(cp, False)`
        and changes no checkpoint, command or job; otherwise a phase mismatch raises
        `WrongPhaseError`.

        When set, the key is claimed first in the same transaction; a key already claimed
        raises `DuplicateDeliveryError` and writes nothing. A `(cp, False)` return still
        commits the claim: the delivery is consumed as already resolved. A raised error
        rolls the claim back, leaving the key free for retry."""
        ...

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

    # Commit scans (bureau-lite)
    def record_commit_scan(
        self,
        *,
        run_id: int,
        commit_sha: str,
        surfaces: Sequence[SurfaceCode],
        risk_tags: Sequence[str],
    ) -> CommitScan:
        """Store one commit's scan with its surfaces and tags in one transaction. A scan
        already stored for `(run_id, commit_sha)` is kept as is: this call writes nothing and
        returns the stored scan."""
        ...

    def list_commit_scans(self, run_id: int) -> list[CommitScan]: ...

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

    def overrule_findings(
        self, verdict_id: int, reasons: Mapping[str, str]
    ) -> list[FindingRecord]: ...

    # Run scope paths
    def replace_run_scope_paths(self, run_id: int, globs: Sequence[str]) -> list[str]: ...

    def list_run_scope_paths(self, run_id: int) -> list[str]: ...
