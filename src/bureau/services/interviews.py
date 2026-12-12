"""Optional spec intake interview services (FR-11; plan S-1).

Shared by the REST `/v1/interviews/*` routes and the bare-root MCP `interview_*` tools.
`control_plane.create_run` stays the direct path; only runs started here park at a `grill`
checkpoint before any worker job exists.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from bureau.exceptions import (
    InvalidRequestError,
    NotFoundError,
    SpecIncompleteError,
    WrongPhaseError,
)
from bureau.models import (
    ArtifactVersion,
    Checkpoint,
    CheckpointOption,
    CommandSource,
    DecidedSource,
    Run,
    RunDecision,
    RuntimeId,
    WorkflowId,
)
from bureau.providers.external_context import ExternalContext, ExternalContextBridge
from bureau.providers.webhook_notifier import WebhookNotifier
from bureau.repositories.protocols import Store
from bureau.rules.interview import (
    GRILL_OPTIONS,
    INTERVIEW_PHASE,
    RATIFICATION_PHASE,
    SPEC_ARTIFACT_NAME,
    SPEC_SLOTS,
    format_turn_provenance,
    grill_question,
    grill_transition,
    missing_slots,
    normalize_slot_value,
    normalize_turn_question,
    render_spec_markdown,
    validate_spec_markdown,
)

MAX_ANSWERS_PER_TURN = len(SPEC_SLOTS)


@dataclass(frozen=True)
class InterviewState:
    run: Run
    decisions: tuple[RunDecision, ...]
    missing_slots: tuple[str, ...]


@dataclass(frozen=True)
class InterviewStart:
    state: InterviewState
    external_context_configured: bool
    # Untrusted text for the caller only; never written to any table.
    external_context: ExternalContext | None


@dataclass(frozen=True)
class InterviewFinish:
    run: Run
    spec: ArtifactVersion
    checkpoint: Checkpoint


def _state(run: Run, decisions: Sequence[RunDecision]) -> InterviewState:
    return InterviewState(
        run=run,
        decisions=tuple(decisions),
        missing_slots=missing_slots(d.decision_key for d in decisions),
    )


def _run_by_slug(store: Store, run_slug: str) -> Run:
    run = store.get_run_by_slug(run_slug)
    if run is None:
        raise NotFoundError("run not found")
    return run


def start_interview(
    store: Store,
    bridge: ExternalContextBridge,
    *,
    slug: str,
    project_slug: str,
    title: str,
    workflow: WorkflowId = "build-review-cold",
    runtime: RuntimeId = "claude",
    full_tilt: bool = False,
    issue_number: int | None = None,
    initial_prompt: str = "",
    source: CommandSource = "mcp",
    actor: str = "operator",
) -> InterviewStart:
    """Create an `awaiting_human/interview` run with no worker job, then ask the bridge.

    Must run on a thread with no running event loop (the bridge drives its own `anyio.run`).
    """
    if "\r" in title or "\n" in title:
        raise InvalidRequestError("title must be a single line")
    project = store.get_project_by_slug(project_slug)
    if project is None:
        raise NotFoundError("project not found")
    run = store.create_interview_run(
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
    )
    context: ExternalContext | None = None
    if bridge.configured:
        context = bridge.fetch_project_context(
            project_slug=project.slug,
            github_repo=project.github_repo,
            title=title,
            brief=initial_prompt or title,
        )
    return InterviewStart(
        state=_state(run, ()),
        external_context_configured=bridge.configured,
        external_context=context,
    )


def answer_interview(
    store: Store,
    *,
    run_slug: str,
    answers: Sequence[tuple[str, str]],
    question: str = "",
    source: CommandSource = "mcp",
    actor: str = "operator",
) -> InterviewState:
    """Upsert 1-5 distinct slots as `(slot, value)` pairs plus one `interview_turn` command.

    Pairs, not a mapping, so a duplicated slot is refused instead of silently collapsing.
    """
    run = _run_by_slug(store, run_slug)
    if not 1 <= len(answers) <= MAX_ANSWERS_PER_TURN:
        raise InvalidRequestError("an interview turn answers one to five slots")
    normalized: dict[str, str] = {}
    for slot, value in answers:
        if slot not in SPEC_SLOTS:
            raise InvalidRequestError("unknown spec slot")
        if slot in normalized:
            raise InvalidRequestError("each slot may be answered once per turn")
        normalized[slot] = normalize_slot_value(value)
    clean_question = normalize_turn_question(question)
    decisions = store.upsert_run_decisions(
        run.id,
        decisions=normalized,
        turn_text=format_turn_provenance(clean_question, normalized),
        source=source,
        actor=actor,
        require_run_phase=INTERVIEW_PHASE,
    )
    return _state(run, decisions)


def finish_interview(
    store: Store, *, run_slug: str, notifier: WebhookNotifier | None = None
) -> InterviewFinish:
    """Render `spec.md` vN from the slots and open its `grill` checkpoint, atomically.

    The card goes out after the store has moved the run to ratification; it adds a best-effort
    notice only and never changes what is enqueued (nothing is, until the grill is approved).
    """
    run = _run_by_slug(store, run_slug)
    # Early read for a clear error; the store re-checks the phase under the run lock.
    if run.phase != INTERVIEW_PHASE:
        raise WrongPhaseError("run is not in the required phase")
    decisions = store.list_run_decisions(run.id)
    slots = {d.decision_key: d.decision_value for d in decisions}
    if missing_slots(slots.keys()):
        raise SpecIncompleteError("every spec slot needs an answer")
    spec_text = render_spec_markdown(run.title, run.slug, run.project_slug, slots)
    validate_spec_markdown(spec_text)
    previous = store.get_artifact(run.id, kind="spec", name=SPEC_ARTIFACT_NAME)
    # A label for the question only; the artifact's version_no is allocated in the transaction.
    next_version = previous.version_no + 1 if previous is not None else 1
    spec, checkpoint = store.open_ratification_checkpoint(
        run.id,
        artifact_kind="spec",
        artifact_name=SPEC_ARTIFACT_NAME,
        content_text=spec_text,
        checkpoint_kind="grill",
        question=grill_question(next_version),
        options=tuple(CheckpointOption(o, k, label) for o, k, label in GRILL_OPTIONS),
        require_run_phase=INTERVIEW_PHASE,
        set_run_phase=RATIFICATION_PHASE,
    )
    updated = store.get_run_by_id(run.id)
    if updated is None:
        raise NotFoundError("run not found")
    if notifier is not None:
        notifier.checkpoint_opened(updated, checkpoint)
    return InterviewFinish(run=updated, spec=spec, checkpoint=checkpoint)


def ratify_spec(
    store: Store,
    *,
    checkpoint: Checkpoint,
    decision: str,
    source: DecidedSource,
    actor: str = "operator",
    delivery_key: str | None = None,
) -> tuple[Checkpoint, bool]:
    """Decide a `grill` checkpoint: approve enqueues the build, revise reopens the interview."""
    transition = grill_transition(decision)
    # Store the normalised key, never the caller's raw text: the worker's spec lookup is an
    # exact match on "approve".
    return store.decide_checkpoint(
        checkpoint.id,
        decision_text=transition.decision,
        source=source,
        actor=actor,
        enqueue=transition.enqueue,
        require_run_phase=RATIFICATION_PHASE,
        set_run_status=transition.run_status,
        set_run_phase=transition.run_phase,
        delivery_key=delivery_key,
    )
