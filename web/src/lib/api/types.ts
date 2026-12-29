// Wire types for the /v1 API, one per serializer in src/bureau/api/serializers.py, field for
// field. Timestamps are ISO 8601 strings.
// shortcut: types are hand-mirrored from the serializers; move to OpenAPI codegen if the surface
// outgrows one reviewer.

// String unions from src/bureau/models.py.
export type WorkflowId =
  | "feature"
  | "execute-plan"
  | "bureau-lite"
  | "build-review-cold"
  | "bug-fix"
  | "code-review";

export type RunStatus =
  | "queued"
  | "running"
  | "awaiting_human"
  | "paused"
  | "complete"
  | "failed"
  | "cancelled";

export type RuntimeId = "claude" | "openai";
export type TierName = "cheap" | "standard" | "strong" | "frontier" | "escalated";

export type ArtifactKind =
  | "spec"
  | "plan"
  | "prompt"
  | "design_brief"
  | "design_manifest"
  | "diff"
  | "repro";

export type CheckpointKind =
  | "grill"
  | "design_model"
  | "design_handoff"
  | "routine"
  | "integration"
  | "genuine_fork"
  | "external_action";

export type CheckpointStatus = "open" | "resolved" | "superseded";
export type DecidedSource = "web" | "mcp" | "webhook" | "cold_reviewer";
export type CommandSource = "web" | "mcp" | "webhook" | "system";
export type CommandKind =
  | "dispatch"
  | "message"
  | "checkpoint_decide"
  | "set_full_tilt"
  | "shift_workflow"
  | "pause"
  | "resume"
  | "cancel"
  | "interview_turn";
export type SpawnStatus = "started" | "complete" | "failed" | "timed_out" | "terminated";
export type ReviewMode = "spec_plan" | "prompts" | "build_diff" | "code_review" | "cold_checkpoint";
export type VerdictDecision =
  | "APPROVED"
  | "APPROVED_WITH_WARNINGS"
  | "BLOCKED"
  | "PROCEED"
  | "REVISE"
  | "ESCALATE";
export type FindingSeverity = "blocker" | "warning";
export type FindingDomain = "requirements" | "architecture" | "prompts" | "code";
export type FindingStatus = "raised" | "closed" | "overruled";
export type SurfaceCode = "S1" | "S2" | "S3" | "S4" | "S5";
export type ProbeOutcome = "up" | "down" | "error";
export type GateMode = "local" | "ci";

// From src/bureau/rules/interview.py.
export type SpecSlot = "outcome" | "scope" | "non_goals" | "risk_surfaces" | "acceptance_criteria";

export interface ProjectGate {
  name: string;
  command: string;
  local_only: boolean;
}

export interface Project {
  id: number;
  slug: string;
  github_repo: string;
  default_base_branch: string;
  allow_third_party_review: boolean;
  ci_covers_full_suite: boolean;
  gates: ProjectGate[];
  stack_tags: string[];
  created_at: string;
}

export interface Run {
  id: number;
  slug: string;
  project_id: number;
  project_slug: string;
  campaign_id: number | null;
  title: string;
  workflow: WorkflowId;
  status: RunStatus;
  phase: string;
  runtime: RuntimeId;
  full_tilt: boolean;
  worktree_path: string | null;
  branch: string | null;
  base_sha: string | null;
  head_sha: string | null;
  issue_number: number | null;
  pr_number: number | null;
  created_at: string;
  updated_at: string;
  closed_at: string | null;
}

export interface Command {
  id: number;
  run_id: number;
  source: CommandSource;
  kind: CommandKind;
  actor: string;
  body_text: string;
  processed_at: string | null;
  created_at: string;
}

export interface CheckpointOption {
  ordinal: number;
  option_key: string;
  label: string;
}

export interface Checkpoint {
  id: number;
  run_id: number;
  seq_no: number;
  kind: CheckpointKind;
  status: CheckpointStatus;
  artifact_version_id: number | null;
  question: string;
  options: CheckpointOption[];
  signals: number[];
  decision_text: string | null;
  decided_source: DecidedSource | null;
  raised_at: string;
  resolved_at: string | null;
}

export interface Spawn {
  id: number;
  run_id: number;
  role: string;
  host: string;
  configured_model: string;
  actual_model: string;
  override_reason: string | null;
  attempt_no: number;
  is_rework: boolean;
  status: SpawnStatus;
  turns: number | null;
  input_tokens: number | null;
  cache_create_tokens: number | null;
  cache_read_tokens: number | null;
  output_tokens: number | null;
  advisor_tokens: number | null;
  started_at: string;
  ended_at: string | null;
}

export interface GateRun {
  id: number;
  run_id: number;
  checkpoint_id: number | null;
  mode: GateMode;
  head_sha: string;
  gate_name: string;
  exit_code: number;
  duration_ms: number;
  surfaces: SurfaceCode[];
  created_at: string;
}

export interface Finding {
  id: number;
  code: string;
  severity: FindingSeverity;
  root_domain: FindingDomain;
  anchor_path: string;
  anchor_quote: string;
  summary: string;
  status: FindingStatus;
}

export interface Verdict {
  id: number;
  run_id: number;
  checkpoint_id: number | null;
  spawn_id: number;
  review_mode: ReviewMode;
  artifact_version_id: number | null;
  git_head_sha: string | null;
  diff_sha: string | null;
  decision: VerdictDecision;
  findings: Finding[];
  created_at: string;
}

export interface Artifact {
  id: number;
  run_id: number;
  kind: ArtifactKind;
  name: string;
  version_no: number;
  sha256: string;
  git_base_sha: string | null;
  git_head_sha: string | null;
  created_by_spawn_id: number | null;
  created_at: string;
  // Present on single-artifact reads and interview finish; absent in run detail lists.
  content_text?: string;
}

export interface RunDecision {
  key: string;
  value: string;
}

export interface RunDetail {
  run: Run;
  checkpoints: Checkpoint[];
  spawns: Spawn[];
  gate_runs: GateRun[];
  verdicts: Verdict[];
  artifacts: Artifact[];
  decisions: RunDecision[];
}

export interface InterviewState {
  run: Run;
  decisions: RunDecision[];
  missing_slots: SpecSlot[];
}

export interface ExternalContext {
  configured: boolean;
  // Untrusted external text: render as plain text only.
  text: string | null;
  truncated: boolean;
}

export interface InterviewStart extends InterviewState {
  external_context: ExternalContext;
}

export interface InterviewFinish {
  run: Run;
  spec: Artifact;
  checkpoint: Checkpoint;
}

export interface Probe {
  id: number;
  slug: string;
  display_name: string;
  target_url: string;
  expected_status: number;
  enabled: boolean;
  created_at: string;
  last_checked_at: string | null;
  last_outcome: ProbeOutcome | null;
  last_status: number | null;
  last_latency_ms: number | null;
  last_error_class: string | null;
}

export interface Telemetry {
  queue: {
    pending_jobs: number;
    active_leases: number;
    open_checkpoints: number;
    open_spawns: number;
  };
  tokens_24h: {
    turns: number;
    input_tokens: number;
    cache_create_tokens: number;
    cache_read_tokens: number;
    output_tokens: number;
    advisor_tokens: number;
  };
  host: {
    load_avg_1m: number | null;
    load_avg_5m: number | null;
    load_avg_15m: number | null;
    cpu_count: number | null;
    cgroup_memory_current_bytes: number | null;
    cgroup_memory_max_bytes: number | null;
    cgroup_cpu_quota_cores: number | null;
  };
}

// GET /v1/ops/routing (serialize_routing_policy). Each list comes sorted by the API: tiers by
// runtime then tier rank, roles by role_key, rungs by (runtime, bounce_no).
export interface RoutingTier {
  runtime: RuntimeId;
  tier: TierName;
  model_slug: string;
}

export interface RolePolicy {
  role_key: string;
  default_tier: TierName;
  fresh_context_required: boolean;
  floor_tier: TierName;
}

export interface EscalationRung {
  runtime: RuntimeId;
  bounce_no: number;
  target_tier: TierName;
}

export interface RoutingPolicy {
  routing_tiers: RoutingTier[];
  role_policies: RolePolicy[];
  escalation_rungs: EscalationRung[];
}

export interface ArtifactDiff {
  run_slug: string;
  kind: ArtifactKind;
  name: string;
  from_version: number;
  to_version: number;
  unified_diff: string;
}

export interface ValidationErrorField {
  loc: (string | number)[];
  msg: string;
}

export type ApiErrorBody =
  | { error: string }
  | { error: "invalid_request"; fields: ValidationErrorField[] };

// Request bodies: the pydantic models in src/bureau/api/app.py (unknown keys are refused).
export interface RunCreateBody {
  slug: string;
  project_slug: string;
  title: string;
  workflow?: WorkflowId;
  runtime?: RuntimeId;
  full_tilt?: boolean;
  issue_number?: number | null;
  initial_prompt?: string;
}

export type InterviewStartBody = RunCreateBody;

export interface SlotAnswer {
  slot: SpecSlot;
  value: string;
}

export interface InterviewAnswerBody {
  answers: SlotAnswer[];
  question?: string;
}

export interface ProbeUpsertBody {
  slug: string;
  display_name: string;
  target_url: string;
  expected_status?: number;
  enabled?: boolean;
}
