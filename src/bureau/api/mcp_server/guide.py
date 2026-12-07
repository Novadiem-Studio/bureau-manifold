"""Fixed `guide_get` reference topics for Bureau: Manifold MCP clients."""

from __future__ import annotations

from typing import Literal

GuideTopic = Literal["overview", "projects", "runs", "checkpoints", "artifacts"]

TOPICS: tuple[GuideTopic, ...] = ("overview", "projects", "runs", "checkpoints", "artifacts")

GUIDE_TEXT: dict[GuideTopic, str] = {
    "overview": (
        "The Bureau: Manifold (2.0) orchestrates multi-agent engineering runs backed by Postgres "
        "17 and isolated clean-room cold reviews.\n\n"
        "Topics:\n"
        "- projects: project_list, project_upsert\n"
        "- runs: run_create, run_list, run_get, run_message, run_update\n"
        "- checkpoints: checkpoint_list, checkpoint_decide\n"
        "- artifacts: artifact_get, artifact_diff\n\n"
        "Rules:\n"
        "- Always read open checkpoints before calling checkpoint_decide.\n"
        "- External actions (such as PR merge commits) require explicit operator approval.\n"
        "- Squash merges are permanently forbidden; merges always create a merge commit."
    ),
    "projects": (
        "Project registry tools:\n"
        "- project_list(limit=50): list registered projects, gates, and stack tags.\n"
        "- project_upsert(slug, github_repo, default_base_branch='main', "
        "allow_third_party_review=False, ci_covers_full_suite=False, gates=[], stack_tags=[]): "
        "register or update a target repository and its local/CI gate commands."
    ),
    "runs": (
        "Run lifecycle tools:\n"
        "- run_create(slug, project_slug, title, workflow, runtime='claude', full_tilt=False, "
        "issue_number=None, initial_prompt=''): create and enqueue a new run.\n"
        "- run_list(status=None, project_slug=None, limit=50): list runs.\n"
        "- run_get(run_slug): return run state, checkpoints, spawns, gate runs, verdicts, and "
        "immutable artifact metadata.\n"
        "- run_message(run_slug, message): append a steering message and wake the worker.\n"
        "- run_update(run_slug, action, value=''): pause, resume, cancel, set_full_tilt, or "
        "shift_workflow."
    ),
    "checkpoints": (
        "Human and cold-review gate tools:\n"
        "- checkpoint_list(run_slug, open_only=True): list open or historical checkpoints.\n"
        "- checkpoint_decide(checkpoint_id, decision): idempotently resolve an open checkpoint "
        "(for external_action merge gates, pass 'approve' or 'hold') and wake the worker."
    ),
    "artifacts": (
        "Immutable versioned artifact tools:\n"
        "- artifact_get(run_slug, kind, name, version_no=None): read latest or specific version "
        "of a spec, plan, prompt, diff, or repro artifact.\n"
        "- artifact_diff(run_slug, kind, name, from_version, to_version): compute a unified diff "
        "across two immutable versions."
    ),
}


def get_guide(topic: GuideTopic | None = None) -> dict[str, object]:
    chosen: GuideTopic = topic or "overview"
    return {
        "topic": chosen,
        "available_topics": list(TOPICS),
        "content": GUIDE_TEXT[chosen],
    }
