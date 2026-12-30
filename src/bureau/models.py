"""Pure domain data models shared across rules, repositories, services, worker, and API."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

WorkflowId = Literal[
    "feature",
    "execute-plan",
    "bureau-lite",
    "build-review-cold",
    "bug-fix",
    "code-review",
]

# The read-only cold-audit workflow. The API refuses targets for any other workflow and the
# worker refuses to merge it or shift a run into or out of it.
REVIEW_WORKFLOW: Final[WorkflowId] = "code-review"

RunStatus = Literal[
    "queued",
    "running",
    "awaiting_human",
    "paused",
    "complete",
    "failed",
    "cancelled",
]

RuntimeId = Literal["claude", "openai"]
TierName = Literal["cheap", "standard", "strong", "frontier", "escalated"]

CommandSource = Literal["web", "mcp", "webhook", "system"]
CommandKind = Literal[
    "dispatch",
    "message",
    "checkpoint_decide",
    "set_full_tilt",
    "shift_workflow",
    "pause",
    "resume",
    "cancel",
    "interview_turn",
]

SpawnStatus = Literal["started", "complete", "failed", "timed_out", "terminated"]

ArtifactKind = Literal[
    "spec",
    "plan",
    "prompt",
    "design_brief",
    "design_manifest",
    "diff",
    "repro",
]

CheckpointKind = Literal[
    "grill",
    "design_model",
    "design_handoff",
    "routine",
    "integration",
    "genuine_fork",
    "external_action",
]

CheckpointStatus = Literal["open", "resolved", "superseded"]
DecidedSource = Literal["web", "mcp", "webhook", "cold_reviewer"]

ReviewMode = Literal["spec_plan", "prompts", "build_diff", "code_review", "cold_checkpoint"]
VerdictDecision = Literal[
    "APPROVED",
    "APPROVED_WITH_WARNINGS",
    "BLOCKED",
    "PROCEED",
    "REVISE",
    "ESCALATE",
]

FindingSeverity = Literal["blocker", "warning"]
FindingDomain = Literal["requirements", "architecture", "prompts", "code"]
FindingStatus = Literal["raised", "closed", "overruled"]
SurfaceCode = Literal["S1", "S2", "S3", "S4", "S5"]
ProbeOutcome = Literal["up", "down", "error"]


@dataclass(frozen=True)
class ProjectGate:
    name: str
    command: str
    local_only: bool = False


@dataclass(frozen=True)
class Project:
    id: int
    slug: str
    github_repo: str
    default_base_branch: str
    allow_third_party_review: bool
    ci_covers_full_suite: bool
    gates: tuple[ProjectGate, ...]
    stack_tags: tuple[str, ...]
    created_at: datetime


@dataclass(frozen=True)
class Run:
    id: int
    slug: str
    project_id: int
    project_slug: str
    campaign_id: int | None
    title: str
    workflow: WorkflowId
    status: RunStatus
    phase: str
    runtime: RuntimeId
    full_tilt: bool
    worktree_path: str | None
    branch: str | None
    base_sha: str | None
    head_sha: str | None
    issue_number: int | None
    pr_number: int | None
    created_at: datetime
    updated_at: datetime
    closed_at: datetime | None


@dataclass(frozen=True)
class Command:
    id: int
    run_id: int
    source: CommandSource
    kind: CommandKind
    actor: str
    body_text: str
    processed_at: datetime | None
    created_at: datetime


@dataclass(frozen=True)
class RunDecision:
    id: int
    run_id: int
    decision_key: str
    decision_value: str
    created_at: datetime


@dataclass(frozen=True)
class LeasedJob:
    job_id: int
    run_id: int
    leased_by: str
    lease_expires_at: datetime
    attempts: int


@dataclass(frozen=True)
class TokenUsage:
    turns: int = 0
    input_tokens: int = 0
    cache_create_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0
    advisor_tokens: int = 0


@dataclass(frozen=True)
class RunTokenTotals:
    """One run's tokens (input + cache_create + cache_read + output + advisor), any spawn
    status, null as 0. `total_tokens` includes the Conductor's part."""

    conductor_tokens: int
    total_tokens: int


@dataclass(frozen=True)
class OpsSnapshot:
    pending_jobs: int
    active_leases: int
    open_checkpoints: int
    open_spawns: int
    tokens_24h: TokenUsage


@dataclass(frozen=True)
class HostMetrics:
    """Host load and cgroup v2 limits; each field is `None` where it cannot be read."""

    load_avg_1m: float | None
    load_avg_5m: float | None
    load_avg_15m: float | None
    cpu_count: int | None
    cgroup_memory_current_bytes: int | None
    cgroup_memory_max_bytes: int | None
    cgroup_cpu_quota_cores: float | None


@dataclass(frozen=True)
class HealthProbe:
    id: int
    slug: str
    display_name: str
    target_url: str
    expected_status: int
    enabled: bool
    created_at: datetime
    last_checked_at: datetime | None
    last_outcome: ProbeOutcome | None
    last_status: int | None
    last_latency_ms: int | None
    last_error_class: str | None


@dataclass(frozen=True)
class SpawnRecord:
    id: int
    run_id: int
    role: str
    host: str
    configured_model: str
    actual_model: str
    override_reason: str | None
    attempt_no: int
    is_rework: bool
    status: SpawnStatus
    turns: int | None
    input_tokens: int | None
    cache_create_tokens: int | None
    cache_read_tokens: int | None
    output_tokens: int | None
    advisor_tokens: int | None
    started_at: datetime
    ended_at: datetime | None
    phase: str | None = None


@dataclass(frozen=True)
class ArtifactVersion:
    id: int
    run_id: int
    kind: ArtifactKind
    name: str
    version_no: int
    sha256: str
    content_text: str
    git_base_sha: str | None
    git_head_sha: str | None
    created_by_spawn_id: int | None
    created_at: datetime


@dataclass(frozen=True)
class CheckpointOption:
    ordinal: int
    option_key: str
    label: str


@dataclass(frozen=True)
class Checkpoint:
    id: int
    run_id: int
    seq_no: int
    kind: CheckpointKind
    status: CheckpointStatus
    artifact_version_id: int | None
    question: str
    options: tuple[CheckpointOption, ...]
    signals: tuple[int, ...]
    decision_text: str | None
    decided_source: DecidedSource | None
    raised_at: datetime
    resolved_at: datetime | None


@dataclass(frozen=True)
class GateRun:
    id: int
    run_id: int
    checkpoint_id: int | None
    mode: Literal["local", "ci"]
    head_sha: str
    gate_name: str
    exit_code: int
    duration_ms: int
    log_text: str
    surfaces: tuple[SurfaceCode, ...]
    created_at: datetime


@dataclass(frozen=True)
class CommitScan:
    """One stored per-commit risk scan on a `bureau-lite` run; surfaces and tags sorted."""

    id: int
    run_id: int
    commit_sha: str
    surfaces: tuple[SurfaceCode, ...]
    risk_tags: tuple[str, ...]
    scanned_at: datetime

    @property
    def flagged(self) -> bool:
        return bool(self.surfaces or self.risk_tags)


@dataclass(frozen=True)
class FindingInput:
    code: str
    severity: FindingSeverity
    root_domain: FindingDomain
    anchor_path: str
    anchor_quote: str
    summary: str


@dataclass(frozen=True)
class FindingRecord:
    id: int
    verdict_id: int
    code: str
    severity: FindingSeverity
    root_domain: FindingDomain
    anchor_path: str
    anchor_quote: str
    summary: str
    status: FindingStatus
    closed_by_spawn_id: int | None
    overrule_reason: str | None
    created_at: datetime


@dataclass(frozen=True)
class VerdictRecord:
    id: int
    run_id: int
    checkpoint_id: int | None
    spawn_id: int
    review_mode: ReviewMode
    artifact_version_id: int | None
    git_head_sha: str | None
    diff_sha: str | None
    decision: VerdictDecision
    findings: tuple[FindingRecord, ...]
    created_at: datetime


@dataclass(frozen=True)
class RolePolicyConfig:
    role_key: str
    default_tier: TierName
    fresh_context_required: bool
    floor_tier: TierName


@dataclass(frozen=True)
class RoutingPolicySnapshot:
    tier_models: dict[tuple[RuntimeId, TierName], str]
    roles: dict[str, RolePolicyConfig]
    escalation_rungs: dict[tuple[RuntimeId, int], TierName]
