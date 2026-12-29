"""JSON-safe dictionary serializers shared across MCP structured content and FastAPI routes."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from bureau.models import (
    ArtifactVersion,
    Checkpoint,
    Command,
    GateRun,
    HealthProbe,
    HostMetrics,
    OpsSnapshot,
    Project,
    RoutingPolicySnapshot,
    Run,
    RunDecision,
    SpawnRecord,
    VerdictRecord,
)
from bureau.rules.routing import TIER_ORDER
from bureau.services.control_plane import ArtifactDiff, RunDetail
from bureau.services.interviews import InterviewFinish, InterviewStart, InterviewState


def serialize_project(project: Project) -> dict[str, Any]:
    return {
        "id": project.id,
        "slug": project.slug,
        "github_repo": project.github_repo,
        "default_base_branch": project.default_base_branch,
        "allow_third_party_review": project.allow_third_party_review,
        "ci_covers_full_suite": project.ci_covers_full_suite,
        "gates": [
            {"name": g.name, "command": g.command, "local_only": g.local_only}
            for g in project.gates
        ],
        "stack_tags": list(project.stack_tags),
        "created_at": project.created_at.isoformat(),
    }


def serialize_routing_policy(snapshot: RoutingPolicySnapshot) -> dict[str, Any]:
    # The repository reads have no `order by`, so the order is fixed here. Tiers go in rank
    # order (cheap first), so a client can show them as they come.
    return {
        "routing_tiers": [
            {"runtime": runtime, "tier": tier, "model_slug": slug}
            for (runtime, tier), slug in sorted(
                snapshot.tier_models.items(), key=lambda kv: (kv[0][0], TIER_ORDER[kv[0][1]])
            )
        ],
        "role_policies": [
            {
                "role_key": role.role_key,
                "default_tier": role.default_tier,
                "fresh_context_required": role.fresh_context_required,
                "floor_tier": role.floor_tier,
            }
            for _key, role in sorted(snapshot.roles.items())
        ],
        "escalation_rungs": [
            {"runtime": runtime, "bounce_no": bounce_no, "target_tier": tier}
            for (runtime, bounce_no), tier in sorted(snapshot.escalation_rungs.items())
        ],
    }


def serialize_run(run: Run) -> dict[str, Any]:
    return {
        "id": run.id,
        "slug": run.slug,
        "project_id": run.project_id,
        "project_slug": run.project_slug,
        "campaign_id": run.campaign_id,
        "title": run.title,
        "workflow": run.workflow,
        "status": run.status,
        "phase": run.phase,
        "runtime": run.runtime,
        "full_tilt": run.full_tilt,
        "worktree_path": run.worktree_path,
        "branch": run.branch,
        "base_sha": run.base_sha,
        "head_sha": run.head_sha,
        "issue_number": run.issue_number,
        "pr_number": run.pr_number,
        "created_at": run.created_at.isoformat(),
        "updated_at": run.updated_at.isoformat(),
        "closed_at": run.closed_at.isoformat() if run.closed_at is not None else None,
    }


def serialize_command(cmd: Command) -> dict[str, Any]:
    return {
        "id": cmd.id,
        "run_id": cmd.run_id,
        "source": cmd.source,
        "kind": cmd.kind,
        "actor": cmd.actor,
        "body_text": cmd.body_text,
        "processed_at": cmd.processed_at.isoformat() if cmd.processed_at is not None else None,
        "created_at": cmd.created_at.isoformat(),
    }


def serialize_checkpoint(cp: Checkpoint) -> dict[str, Any]:
    return {
        "id": cp.id,
        "run_id": cp.run_id,
        "seq_no": cp.seq_no,
        "kind": cp.kind,
        "status": cp.status,
        "artifact_version_id": cp.artifact_version_id,
        "question": cp.question,
        "options": [
            {"ordinal": o.ordinal, "option_key": o.option_key, "label": o.label}
            for o in cp.options
        ],
        "signals": list(cp.signals),
        "decision_text": cp.decision_text,
        "decided_source": cp.decided_source,
        "raised_at": cp.raised_at.isoformat(),
        "resolved_at": cp.resolved_at.isoformat() if cp.resolved_at is not None else None,
    }


def serialize_spawn(spawn: SpawnRecord) -> dict[str, Any]:
    return {
        "id": spawn.id,
        "run_id": spawn.run_id,
        "role": spawn.role,
        "host": spawn.host,
        "configured_model": spawn.configured_model,
        "actual_model": spawn.actual_model,
        "override_reason": spawn.override_reason,
        "attempt_no": spawn.attempt_no,
        "is_rework": spawn.is_rework,
        "status": spawn.status,
        "turns": spawn.turns,
        "input_tokens": spawn.input_tokens,
        "cache_create_tokens": spawn.cache_create_tokens,
        "cache_read_tokens": spawn.cache_read_tokens,
        "output_tokens": spawn.output_tokens,
        "advisor_tokens": spawn.advisor_tokens,
        "started_at": spawn.started_at.isoformat(),
        "ended_at": spawn.ended_at.isoformat() if spawn.ended_at is not None else None,
    }


def serialize_gate_run(gate: GateRun) -> dict[str, Any]:
    return {
        "id": gate.id,
        "run_id": gate.run_id,
        "checkpoint_id": gate.checkpoint_id,
        "mode": gate.mode,
        "head_sha": gate.head_sha,
        "gate_name": gate.gate_name,
        "exit_code": gate.exit_code,
        "duration_ms": gate.duration_ms,
        "surfaces": list(gate.surfaces),
        "created_at": gate.created_at.isoformat(),
    }


def serialize_verdict(verdict: VerdictRecord) -> dict[str, Any]:
    return {
        "id": verdict.id,
        "run_id": verdict.run_id,
        "checkpoint_id": verdict.checkpoint_id,
        "spawn_id": verdict.spawn_id,
        "review_mode": verdict.review_mode,
        "artifact_version_id": verdict.artifact_version_id,
        "git_head_sha": verdict.git_head_sha,
        "diff_sha": verdict.diff_sha,
        "decision": verdict.decision,
        "findings": [
            {
                "id": f.id,
                "code": f.code,
                "severity": f.severity,
                "root_domain": f.root_domain,
                "anchor_path": f.anchor_path,
                "anchor_quote": f.anchor_quote,
                "summary": f.summary,
                "status": f.status,
            }
            for f in verdict.findings
        ],
        "created_at": verdict.created_at.isoformat(),
    }


def serialize_artifact(art: ArtifactVersion, *, include_content: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": art.id,
        "run_id": art.run_id,
        "kind": art.kind,
        "name": art.name,
        "version_no": art.version_no,
        "sha256": art.sha256,
        "git_base_sha": art.git_base_sha,
        "git_head_sha": art.git_head_sha,
        "created_by_spawn_id": art.created_by_spawn_id,
        "created_at": art.created_at.isoformat(),
    }
    if include_content:
        out["content_text"] = art.content_text
    return out


def serialize_run_detail(detail: RunDetail) -> dict[str, Any]:
    return {
        "run": serialize_run(detail.run),
        "checkpoints": [serialize_checkpoint(cp) for cp in detail.checkpoints],
        "spawns": [serialize_spawn(s) for s in detail.spawns],
        "gate_runs": [serialize_gate_run(g) for g in detail.gate_runs],
        "verdicts": [serialize_verdict(v) for v in detail.verdicts],
        "artifacts": [serialize_artifact(a, include_content=False) for a in detail.artifacts],
        "decisions": serialize_decisions(detail.decisions),
    }


def serialize_decisions(decisions: Sequence[RunDecision]) -> list[dict[str, Any]]:
    return [{"key": d.decision_key, "value": d.decision_value} for d in decisions]


def serialize_interview_state(state: InterviewState) -> dict[str, Any]:
    return {
        "run": serialize_run(state.run),
        "decisions": serialize_decisions(state.decisions),
        "missing_slots": list(state.missing_slots),
    }


def serialize_interview_start(started: InterviewStart) -> dict[str, Any]:
    # `text` is untrusted external data for the caller only; null when unconfigured or the
    # bridge call failed.
    context = started.external_context
    out = serialize_interview_state(started.state)
    out["external_context"] = {
        "configured": started.external_context_configured,
        "text": context.text if context is not None else None,
        "truncated": context.truncated if context is not None else False,
    }
    return out


def serialize_interview_finish(finished: InterviewFinish) -> dict[str, Any]:
    return {
        "run": serialize_run(finished.run),
        "spec": serialize_artifact(finished.spec, include_content=True),
        "checkpoint": serialize_checkpoint(finished.checkpoint),
    }


def serialize_probe(probe: HealthProbe) -> dict[str, Any]:
    return {
        "id": probe.id,
        "slug": probe.slug,
        "display_name": probe.display_name,
        "target_url": probe.target_url,
        "expected_status": probe.expected_status,
        "enabled": probe.enabled,
        "created_at": probe.created_at.isoformat(),
        "last_checked_at": (
            probe.last_checked_at.isoformat() if probe.last_checked_at is not None else None
        ),
        "last_outcome": probe.last_outcome,
        "last_status": probe.last_status,
        "last_latency_ms": probe.last_latency_ms,
        "last_error_class": probe.last_error_class,
    }


def serialize_telemetry(snapshot: OpsSnapshot, host: HostMetrics) -> dict[str, Any]:
    tokens = snapshot.tokens_24h
    return {
        "queue": {
            "pending_jobs": snapshot.pending_jobs,
            "active_leases": snapshot.active_leases,
            "open_checkpoints": snapshot.open_checkpoints,
            "open_spawns": snapshot.open_spawns,
        },
        "tokens_24h": {
            "turns": tokens.turns,
            "input_tokens": tokens.input_tokens,
            "cache_create_tokens": tokens.cache_create_tokens,
            "cache_read_tokens": tokens.cache_read_tokens,
            "output_tokens": tokens.output_tokens,
            "advisor_tokens": tokens.advisor_tokens,
        },
        "host": {
            "load_avg_1m": host.load_avg_1m,
            "load_avg_5m": host.load_avg_5m,
            "load_avg_15m": host.load_avg_15m,
            "cpu_count": host.cpu_count,
            "cgroup_memory_current_bytes": host.cgroup_memory_current_bytes,
            "cgroup_memory_max_bytes": host.cgroup_memory_max_bytes,
            "cgroup_cpu_quota_cores": host.cgroup_cpu_quota_cores,
        },
    }


def serialize_artifact_diff(diff: ArtifactDiff) -> dict[str, Any]:
    return {
        "run_slug": diff.run_slug,
        "kind": diff.kind,
        "name": diff.name,
        "from_version": diff.from_version,
        "to_version": diff.to_version,
        "unified_diff": diff.unified_diff,
    }
