"""Control-plane services shared by FastAPI `/v1/*` routes and bare-root MCP tools."""

from __future__ import annotations

import difflib
import re
from collections.abc import Sequence
from dataclasses import dataclass

from bureau.exceptions import InvalidRequestError, NotFoundError
from bureau.models import REVIEW_WORKFLOW as REVIEW_WORKFLOW
from bureau.models import (
    ArtifactKind,
    ArtifactVersion,
    Checkpoint,
    Command,
    CommandKind,
    CommandSource,
    DecidedSource,
    GateRun,
    Project,
    ProjectGate,
    Run,
    RunDecision,
    RunStatus,
    RuntimeId,
    SpawnRecord,
    VerdictRecord,
    WorkflowId,
)
from bureau.repositories.protocols import Store
from bureau.rules.interview import INTAKE_PHASES
from bureau.services import interviews

_TARGET_BRANCH_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}")


@dataclass(frozen=True)
class RunDetail:
    run: Run
    checkpoints: tuple[Checkpoint, ...]
    spawns: tuple[SpawnRecord, ...]
    gate_runs: tuple[GateRun, ...]
    verdicts: tuple[VerdictRecord, ...]
    artifacts: tuple[ArtifactVersion, ...]
    decisions: tuple[RunDecision, ...]


@dataclass(frozen=True)
class ArtifactDiff:
    run_slug: str
    kind: ArtifactKind
    name: str
    from_version: int
    to_version: int
    unified_diff: str


def list_projects(store: Store, *, limit: int = 50) -> list[Project]:
    return store.list_projects(limit=limit)


def upsert_project(
    store: Store,
    *,
    slug: str,
    github_repo: str,
    default_base_branch: str = "main",
    allow_third_party_review: bool = False,
    ci_covers_full_suite: bool = False,
    gates: Sequence[ProjectGate] = (),
    stack_tags: Sequence[str] = (),
) -> Project:
    return store.upsert_project(
        slug=slug,
        github_repo=github_repo,
        default_base_branch=default_base_branch,
        allow_third_party_review=allow_third_party_review,
        ci_covers_full_suite=ci_covers_full_suite,
        gates=gates,
        stack_tags=stack_tags,
    )


def create_run(
    store: Store,
    *,
    slug: str,
    project_slug: str,
    title: str,
    workflow: WorkflowId,
    runtime: RuntimeId = "claude",
    full_tilt: bool = False,
    issue_number: int | None = None,
    initial_prompt: str = "",
    source: CommandSource = "mcp",
    actor: str = "operator",
    target_branch: str | None = None,
    target_pr_number: int | None = None,
) -> Run:
    _check_review_target(workflow, target_branch, target_pr_number)
    project = store.get_project_by_slug(project_slug)
    if project is None:
        raise NotFoundError("project not found")
    return store.create_run(
        slug=slug,
        project_id=project.id,
        title=title,
        workflow=workflow,
        runtime=runtime,
        full_tilt=full_tilt,
        issue_number=issue_number,
        initial_prompt=initial_prompt,
        source=source,
        actor=actor,
        enqueue=True,
        branch=target_branch,
        pr_number=target_pr_number,
    )


def _check_review_target(
    workflow: WorkflowId, target_branch: str | None, target_pr_number: int | None
) -> None:
    """`code-review` names exactly one target; no other workflow takes one. Fixed text only."""
    given = (target_branch is not None) + (target_pr_number is not None)
    if workflow != REVIEW_WORKFLOW:
        if given:
            raise InvalidRequestError("review targets apply only to code-review runs")
        return
    if given != 1:
        raise InvalidRequestError(
            "code-review needs exactly one of target_branch or target_pr_number"
        )
    if target_branch is not None and (
        _TARGET_BRANCH_RE.fullmatch(target_branch) is None or ".." in target_branch
    ):
        raise InvalidRequestError("target_branch is not a valid branch name")
    if target_pr_number is not None and target_pr_number < 1:
        raise InvalidRequestError("target_pr_number must be a positive integer")


def list_runs(
    store: Store,
    *,
    status: RunStatus | None = None,
    project_slug: str | None = None,
    limit: int = 50,
) -> list[Run]:
    return store.list_runs(status=status, project_slug=project_slug, limit=limit)


def get_run_detail(store: Store, slug: str) -> RunDetail:
    run = store.get_run_by_slug(slug)
    if run is None:
        raise NotFoundError("run not found")
    return RunDetail(
        run=run,
        checkpoints=tuple(store.list_checkpoints(run.id, open_only=False)),
        spawns=tuple(store.list_spawns(run.id)),
        gate_runs=tuple(store.list_gate_runs(run.id)),
        verdicts=tuple(store.list_verdicts(run.id)),
        artifacts=tuple(store.list_artifacts(run.id)),
        decisions=tuple(store.list_run_decisions(run.id)),
    )


def send_run_message(
    store: Store,
    *,
    run_slug: str,
    message: str,
    source: CommandSource,
    actor: str = "operator",
    delivery_key: str | None = None,
) -> Command:
    run = store.get_run_by_slug(run_slug)
    if run is None:
        raise NotFoundError("run not found")
    if not message.strip():
        raise InvalidRequestError("message cannot be empty")
    # An intake run records steering without a worker job; the approval's job drains it.
    return store.append_command(
        run_id=run.id,
        source=source,
        kind="message",
        body_text=message.strip(),
        actor=actor,
        enqueue=run.phase not in INTAKE_PHASES,
        delivery_key=delivery_key,
    )


def update_run(
    store: Store,
    *,
    run_slug: str,
    action: LiteralAction,
    source: CommandSource,
    actor: str = "operator",
    value: str = "",
) -> Run:
    run = store.get_run_by_slug(run_slug)
    if run is None:
        raise NotFoundError("run not found")

    kind_map: dict[str, CommandKind] = {
        "pause": "pause",
        "resume": "resume",
        "cancel": "cancel",
        "set_full_tilt": "set_full_tilt",
        "shift_workflow": "shift_workflow",
    }
    cmd_kind = kind_map.get(action)
    if cmd_kind is None:
        raise InvalidRequestError(f"unsupported run update action: {action}")
    if cmd_kind == "shift_workflow" and value.strip() not in {
        "feature",
        "execute-plan",
        "bureau-lite",
        "build-review-cold",
        "bug-fix",
        "code-review",
    }:
        raise InvalidRequestError("shift_workflow requires a valid workflow id in value")
    # A code-review run's branch / pr_number are its reviewed target, so no shift may hand them
    # to a build workflow as its own, or a build branch to a code-review run as its target.
    if cmd_kind == "shift_workflow" and REVIEW_WORKFLOW in {run.workflow, value.strip()}:
        raise InvalidRequestError("shift_workflow does not apply to code-review")

    if cmd_kind == "cancel":
        # One guarded store write cancels a run still in intake. `None` means the run has left
        # intake (just approved, say), so the worker cancels it via today's enqueued path.
        cancelled = store.cancel_intake_run(
            run.id, intake_phases=INTAKE_PHASES, source=source, actor=actor
        )
        if cancelled is not None:
            return cancelled
        enqueue = True
    else:
        # Phases only leave intake forward, so this unlocked read can never enqueue an intake run.
        enqueue = run.phase not in INTAKE_PHASES

    store.append_command(
        run_id=run.id,
        source=source,
        kind=cmd_kind,
        body_text=value or action,
        actor=actor,
        enqueue=enqueue,
    )
    updated = store.get_run_by_id(run.id)
    if updated is None:
        raise NotFoundError("run not found")
    return updated


LiteralAction = str


def list_checkpoints(
    store: Store,
    *,
    run_slug: str,
    open_only: bool = True,
) -> list[Checkpoint]:
    run = store.get_run_by_slug(run_slug)
    if run is None:
        raise NotFoundError("run not found")
    return store.list_checkpoints(run.id, open_only=open_only)


def decide_checkpoint(
    store: Store,
    *,
    checkpoint_id: int,
    decision: str,
    source: DecidedSource,
    actor: str = "operator",
    delivery_key: str | None = None,
) -> tuple[Checkpoint, bool]:
    cleaned = decision.strip()
    if not cleaned:
        raise InvalidRequestError("decision cannot be empty")
    checkpoint = store.get_checkpoint(checkpoint_id)
    if checkpoint is None:
        raise NotFoundError("checkpoint not found")
    if checkpoint.kind == "grill":
        return interviews.ratify_spec(
            store,
            checkpoint=checkpoint,
            decision=decision,
            source=source,
            actor=actor,
            delivery_key=delivery_key,
        )
    return store.decide_checkpoint(
        checkpoint_id,
        decision_text=cleaned,
        source=source,
        actor=actor,
        enqueue=True,
        delivery_key=delivery_key,
    )


def get_artifact(
    store: Store,
    *,
    run_slug: str,
    kind: ArtifactKind,
    name: str,
    version_no: int | None = None,
) -> ArtifactVersion:
    run = store.get_run_by_slug(run_slug)
    if run is None:
        raise NotFoundError("run not found")
    art = store.get_artifact(run.id, kind=kind, name=name, version_no=version_no)
    if art is None:
        raise NotFoundError("artifact not found")
    return art


def diff_artifacts(
    store: Store,
    *,
    run_slug: str,
    kind: ArtifactKind,
    name: str,
    from_version: int,
    to_version: int,
) -> ArtifactDiff:
    if from_version < 1 or to_version < 1:
        raise InvalidRequestError("version numbers must be >= 1")
    first = get_artifact(store, run_slug=run_slug, kind=kind, name=name, version_no=from_version)
    second = get_artifact(store, run_slug=run_slug, kind=kind, name=name, version_no=to_version)
    diff_lines = difflib.unified_diff(
        first.content_text.splitlines(keepends=True),
        second.content_text.splitlines(keepends=True),
        fromfile=f"{name}@v{from_version}",
        tofile=f"{name}@v{to_version}",
    )
    return ArtifactDiff(
        run_slug=run_slug,
        kind=kind,
        name=name,
        from_version=from_version,
        to_version=to_version,
        unified_diff="".join(diff_lines),
    )
