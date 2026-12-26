"""Planning driver for the `feature` and `execute-plan` workflows (FR-3, FR-4, FR-5).

`drive` loops over planning phases until the run parks at a checkpoint, closes, or raises:

- `queued`: read-only checkout of the base branch for the producers.
- `triage`: one Conductor triage (retried on `ConductorOutputError` only) writes the scope globs;
  a workflow mismatch parks at a `routine` checkpoint (`keep` / `shift`).
- `analysis` (feature) and `architecture`: producer spawns in the read-only checkout. Every parsed
  reply is saved as a new planning version; the Architect's pair must pass `check_spec_plan`.
- `spec_plan_review` / `prompts_review`: one clean-room cold review of the stage's latest
  planning primary (`spec.md` / `prompts.md`); a BLOCKED verdict goes to Conductor `adjudicate`
  (D-8: overrules persisted first, then any `fork`, then any `fix`, else advance).
- `prompts`: Spellwright spawns, gated on `check_spec_plan` before `check_prompts`.
- `awaiting_*`: the open gate re-parks while the latest checkpoint of the phase's kind is open;
  a decision moves the run on. A fork's `accept` re-checks stored state before any write.
- `planning_complete`: checkout removed, run closed `complete`.

A **planning version** is an `artifact_versions` row with `created_by_spawn_id` set. The
interview's `spec.md` drafts share the series but have no spawn, so they are never preflighted,
passed to a builder as an artifact, or bound to a checkpoint; producers see the ratified text
only through the brief.

The bounce window comes from stored state only: it opens at the most recently resolved checkpoint
of any kind (else at run creation) and counts this role's spawns started after it.

Rework notes come from two places. Rebuilt from stored state every round: the still-`raised`
blockers of the stage's latest verdict (overrules are persisted before any rework, so these are
the `fix`-routed ones) and the preflight report of the latest version. Held in the producer loop
only: the parse error of a malformed reply, which saves nothing, so it reaches the next spawn of
the same job and no other. A restarted job, or a `revise` after an F-C3 fork, respawns without it.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final, Protocol, get_args

from bureau.exceptions import (
    BureauError,
    ConductorOutputError,
    InvalidRequestError,
    ProducerOutputError,
)
from bureau.models import (
    ArtifactKind,
    ArtifactVersion,
    Checkpoint,
    CheckpointKind,
    CheckpointOption,
    FindingRecord,
    Project,
    Run,
    RunStatus,
    SpawnRecord,
    VerdictRecord,
)
from bureau.providers.base import CompletedSpawn, GuaranteedSpawnRunner, SpawnSpec
from bureau.repositories.protocols import Store
from bureau.rules import ast_preflight
from bureau.rules.conductor_schemas import TriageReply, TriageWorkflow
from bureau.rules.interview import compose_cold_task_md, compose_task_brief
from bureau.rules.planning import (
    ANALIZER_JSON_SCHEMA,
    ARCHITECT_JSON_SCHEMA,
    CONDUCTOR_ATTEMPTS,
    PHASE_ANALYSIS,
    PHASE_ARCHITECTURE,
    PHASE_AWAITING_ANALYSIS_FORK,
    PHASE_AWAITING_DESIGN_MODEL,
    PHASE_AWAITING_PROMPTS_FORK,
    PHASE_AWAITING_SPEC_PLAN_FORK,
    PHASE_AWAITING_TRIAGE_DECISION,
    PHASE_AWAITING_TRIAGE_FORK,
    PHASE_PLANNING_COMPLETE,
    PHASE_PROMPTS,
    PHASE_PROMPTS_REVIEW,
    PHASE_QUEUED,
    PHASE_SPEC_PLAN_REVIEW,
    PHASE_TRIAGE,
    SPELLWRIGHT_JSON_SCHEMA,
    ForkCause,
    bounce_window_exhausted,
    build_analizer_prompt,
    build_architect_prompt,
    build_spellwright_prompt,
    fork_options,
    parse_analizer_reply,
    parse_architect_reply,
    parse_spellwright_reply,
)
from bureau.rules.planning_review import PlanningReviewMode
from bureau.rules.routing import resolve_role_model
from bureau.worker.conductor import Conductor
from bureau.worker.git_ops import GitWorktreeManager
from bureau.worker.stager import run_cold_artifact_review

ROLE_ANALIZER: Final = "analizer"
ROLE_ARCHITECT: Final = "architect"
ROLE_SPELLWRIGHT: Final = "spellwright"
ROLE_COLD_REVIEWER: Final = "cold_reviewer"
SPEC_NAME: Final = "spec.md"
PLAN_NAME: Final = "plan.md"
PROMPTS_NAME: Final = "prompts.md"
TASK_NAME: Final = "task.md"
FORK_SIGNALS: Final[tuple[int, ...]] = (7,)


@dataclass(frozen=True)
class _Stage:
    """A reviewed planning stage: its producer, review, fork and primary artifact."""

    mode: PlanningReviewMode
    producer_role: str
    producer_phase: str
    review_phase: str
    fork_phase: str
    primary_kind: ArtifactKind
    primary_name: str
    next_phase: str


_SPEC_PLAN_STAGE: Final = _Stage(
    mode="spec_plan",
    producer_role=ROLE_ARCHITECT,
    producer_phase=PHASE_ARCHITECTURE,
    review_phase=PHASE_SPEC_PLAN_REVIEW,
    fork_phase=PHASE_AWAITING_SPEC_PLAN_FORK,
    primary_kind="spec",
    primary_name=SPEC_NAME,
    next_phase=PHASE_PROMPTS,
)
_PROMPTS_STAGE: Final = _Stage(
    mode="prompts",
    producer_role=ROLE_SPELLWRIGHT,
    producer_phase=PHASE_PROMPTS,
    review_phase=PHASE_PROMPTS_REVIEW,
    fork_phase=PHASE_AWAITING_PROMPTS_FORK,
    primary_kind="prompt",
    primary_name=PROMPTS_NAME,
    next_phase=PHASE_PLANNING_COMPLETE,
)
_STAGE_BY_REVIEW_PHASE: Final = {s.review_phase: s for s in (_SPEC_PLAN_STAGE, _PROMPTS_STAGE)}
_STAGE_BY_FORK_PHASE: Final = {s.fork_phase: s for s in (_SPEC_PLAN_STAGE, _PROMPTS_STAGE)}
_STAGE_BY_ROLE: Final = {s.producer_role: s for s in (_SPEC_PLAN_STAGE, _PROMPTS_STAGE)}

_FIRST_PRODUCER_PHASE: Final[dict[TriageWorkflow, str]] = {
    "feature": PHASE_ANALYSIS,
    "execute-plan": PHASE_ARCHITECTURE,
}
_STAGE_FORK_PHASE: Final[dict[str, str]] = {
    ROLE_ANALIZER: PHASE_AWAITING_ANALYSIS_FORK,
    ROLE_ARCHITECT: PHASE_AWAITING_SPEC_PLAN_FORK,
    ROLE_SPELLWRIGHT: PHASE_AWAITING_PROMPTS_FORK,
}
# Where a fork's `revise` sends the run.
_FORK_REVISE_PHASE: Final[dict[str, str]] = {
    PHASE_AWAITING_TRIAGE_FORK: PHASE_TRIAGE,
    PHASE_AWAITING_ANALYSIS_FORK: PHASE_ANALYSIS,
    PHASE_AWAITING_SPEC_PLAN_FORK: PHASE_ARCHITECTURE,
    PHASE_AWAITING_PROMPTS_FORK: PHASE_PROMPTS,
}


class Heartbeat(Protocol):
    def assert_active(self) -> None: ...


class OpenCheckpoint(Protocol):
    """`StepWorker._open_checkpoint`: create the checkpoint, park the run, send the card."""

    def __call__(
        self,
        run: Run,
        *,
        kind: CheckpointKind,
        question: str,
        options: Sequence[CheckpointOption] = (),
        signals: Sequence[int] = (),
        artifact_version_id: int | None = None,
        status: RunStatus,
        phase: str,
    ) -> Checkpoint: ...


TaskInputs = Callable[[int], tuple[str | None, list[str]]]


def _as_planning_workflow(run: Run) -> TriageWorkflow:
    if run.workflow not in get_args(TriageWorkflow):
        raise InvalidRequestError(f"workflow {run.workflow} is not a planning workflow")
    return "feature" if run.workflow == "feature" else "execute-plan"


def _other_workflow(workflow: TriageWorkflow) -> TriageWorkflow:
    return "execute-plan" if workflow == "feature" else "feature"


class PlanningDriver:
    """Drives one planning run from its stored phase until it parks, closes or raises."""

    def __init__(
        self,
        store: Store,
        spawn_runner: GuaranteedSpawnRunner,
        git_manager: GitWorktreeManager,
        stage_root: Path,
        conductor: Conductor,
        open_checkpoint: OpenCheckpoint,
        task_inputs: TaskInputs,
    ) -> None:
        self._store = store
        self._spawn_runner = spawn_runner
        self._git = git_manager
        self._stage_root = stage_root
        self._conductor = conductor
        self._open_checkpoint = open_checkpoint
        self._task_inputs = task_inputs

    def drive(self, run: Run, project: Project, heartbeat: Heartbeat) -> None:
        current: Run | None = run
        while current is not None:
            current = self._step(current, project, heartbeat)

    def _step(self, run: Run, project: Project, heartbeat: Heartbeat) -> Run | None:
        """Run one phase; return the run to keep going, or None once it parked or closed."""
        phase = run.phase
        if phase == PHASE_QUEUED:
            return self._checkout(run, project, heartbeat)
        if phase == PHASE_TRIAGE:
            return self._triage(run, heartbeat)
        if phase == PHASE_AWAITING_TRIAGE_DECISION:
            return self._triage_decision(run)
        if phase in _FORK_REVISE_PHASE:
            return self._fork_decision(run, project)
        if phase == PHASE_ANALYSIS:
            return self._analysis(run, heartbeat)
        if phase == PHASE_ARCHITECTURE:
            return self._architecture(run, heartbeat)
        if phase == PHASE_AWAITING_DESIGN_MODEL:
            return self._design_model_decision(run, project)
        if phase in _STAGE_BY_REVIEW_PHASE:
            return self._review(run, _STAGE_BY_REVIEW_PHASE[phase], heartbeat)
        if phase == PHASE_PROMPTS:
            return self._prompts(run, heartbeat)
        if phase == PHASE_PLANNING_COMPLETE:
            self._complete(run, project)
            return None
        raise InvalidRequestError(f"planning phase {phase} is not driven by this worker")

    # --- queued and triage ---------------------------------------------------------------------

    def _checkout(self, run: Run, project: Project, heartbeat: Heartbeat) -> Run:
        heartbeat.assert_active()
        path, base_sha = self._git.create_readonly_checkout(
            github_repo=project.github_repo,
            base_branch=project.default_base_branch,
            run_slug=run.slug,
        )
        return self._store.update_run_state(
            run.id,
            status="running",
            phase=PHASE_TRIAGE,
            worktree_path=str(path),
            base_sha=base_sha,
        )

    def _triage(self, run: Run, heartbeat: Heartbeat) -> Run | None:
        brief = self._brief(run)
        reply: TriageReply | None = None
        for _ in range(CONDUCTOR_ATTEMPTS):
            heartbeat.assert_active()
            try:
                reply = self._conductor.triage(run, brief)
                break
            except ConductorOutputError:
                # Only a completed spawn with a bad reply is retried; a spawn that did not
                # complete, or a refused staging dir, is a plain BureauError and fails the job.
                continue
        # The lease may have gone while the Conductor ran: write nothing for another worker's job.
        heartbeat.assert_active()
        if reply is None:
            self._open_fork(
                run,
                cause=ForkCause.CONDUCTOR_TRIAGE_SCHEMA,
                phase=PHASE_AWAITING_TRIAGE_FORK,
                question=(
                    f"The Conductor's triage reply failed its schema {CONDUCTOR_ATTEMPTS} times."
                ),
            )
            return None

        self._store.replace_run_scope_paths(run.id, reply.scope_globs)
        workflow = _as_planning_workflow(run)
        if reply.workflow != workflow:
            self._open_checkpoint(
                run,
                kind="routine",
                question=(
                    f"Triage reads this brief as `{reply.workflow}`, but the run was created as"
                    f" `{workflow}`. Keep `{workflow}`, or shift to `{reply.workflow}`?"
                ),
                options=(
                    CheckpointOption(ordinal=1, option_key="keep", label=f"Keep {workflow}"),
                    CheckpointOption(
                        ordinal=2, option_key="shift", label=f"Shift to {reply.workflow}"
                    ),
                ),
                status="awaiting_human",
                phase=PHASE_AWAITING_TRIAGE_DECISION,
            )
            return None
        return self._store.update_run_state(
            run.id, status="running", phase=_FIRST_PRODUCER_PHASE[workflow]
        )

    # --- decisions -----------------------------------------------------------------------------

    def _decided(self, run: Run, kind: CheckpointKind) -> str | None:
        """The open gate: the latest `kind` checkpoint's decision, or None after re-parking."""
        latest = self._latest_checkpoint(run.id, kind)
        if latest is None:
            raise InvalidRequestError(f"phase {run.phase} has no {kind} checkpoint")
        if latest.status == "open":
            self._store.update_run_state(run.id, status="awaiting_human")
            return None
        return (latest.decision_text or "").strip().lower()

    def _triage_decision(self, run: Run) -> Run | None:
        decision = self._decided(run, "routine")
        if decision is None:
            return None
        workflow = _as_planning_workflow(run)
        if decision == "keep":
            return self._store.update_run_state(
                run.id, status="running", phase=_FIRST_PRODUCER_PHASE[workflow]
            )
        if decision == "shift":
            target = _other_workflow(workflow)
            return self._store.update_run_state(
                run.id, status="running", workflow=target, phase=_FIRST_PRODUCER_PHASE[target]
            )
        raise InvalidRequestError(f"unsupported triage decision: {decision!r}")

    def _fork_decision(self, run: Run, project: Project) -> Run | None:
        decision = self._decided(run, "genuine_fork")
        if decision is None:
            return None
        if decision == "cancel":
            self._cancel(run, project)
            return None
        if decision == "revise":
            return self._store.update_run_state(
                run.id, status="running", phase=_FORK_REVISE_PHASE[run.phase]
            )
        if decision == "accept":
            return self._accept(run)
        raise InvalidRequestError(f"unsupported fork decision: {decision!r}")

    def _accept(self, run: Run) -> Run:
        """Guarded `accept`: re-read stored state and refuse before any write unless the fork is
        bound to the latest primary, a BLOCKED verdict reviews that version, and design is
        approved. The store's option check is the first guard; this one holds even when a fork's
        options were never validated (F-C1 and F-C6 offer `accept` unconditionally)."""
        stage = _STAGE_BY_FORK_PHASE.get(run.phase)
        if stage is None:
            raise InvalidRequestError(f"accept is not a decision at {run.phase}")
        fork = self._latest_checkpoint(run.id, "genuine_fork")
        primary = self._latest_primary(run.id, stage)
        verdict = self._blocked_verdict_on_latest(run.id, stage)
        if (
            fork is None
            or primary is None
            or fork.artifact_version_id != primary.id
            or verdict is None
            or not self._design_approved(run.id)
        ):
            raise InvalidRequestError(
                f"accept refused: no BLOCKED {stage.mode} verdict reviews the latest"
                f" {stage.primary_name} after design approval"
            )
        reason = f"operator accepted at checkpoint {fork.seq_no}"
        reasons = {f.code: reason for f in _raised_blockers(verdict)}
        if reasons:
            self._store.overrule_findings(verdict.id, reasons)
        return self._store.update_run_state(run.id, status="running", phase=stage.next_phase)

    def _design_model_decision(self, run: Run, project: Project) -> Run | None:
        decision = self._decided(run, "design_model")
        if decision is None:
            return None
        if decision == "approve":
            return self._store.update_run_state(
                run.id, status="running", phase=PHASE_SPEC_PLAN_REVIEW
            )
        if decision == "revise":
            return self._store.update_run_state(
                run.id, status="running", phase=PHASE_ARCHITECTURE
            )
        if decision == "cancel":
            self._cancel(run, project)
            return None
        raise InvalidRequestError(f"unsupported design_model decision: {decision!r}")

    def _cancel(self, run: Run, project: Project) -> None:
        if run.worktree_path is not None:
            self._git.remove_worktree(
                github_repo=project.github_repo, worktree_path=Path(run.worktree_path)
            )
        self._store.update_run_state(
            run.id,
            status="cancelled",
            phase="cancelled",
            clear_worktree_path=True,
            closed=True,
        )

    # --- producer stages -----------------------------------------------------------------------

    def _analysis(self, run: Run, heartbeat: Heartbeat) -> Run | None:
        parse_error: str | None = None
        while True:
            bounce_no = self._open_window_or_fork(run, ROLE_ANALIZER)
            if bounce_no is None:
                return None
            spec = self._latest_planning_version(run.id, "spec", SPEC_NAME)
            prompt = build_analizer_prompt(
                title=run.title,
                brief=self._brief(run),
                scope_globs=self._store.list_run_scope_paths(run.id),
                rework_notes=[parse_error] if parse_error is not None else [],
                spec_md=spec.content_text if spec is not None else None,
            )
            heartbeat.assert_active()
            completed = self._spawn(
                run, ROLE_ANALIZER, ANALIZER_JSON_SCHEMA, prompt, bounce_no, heartbeat
            )
            try:
                reply = parse_analizer_reply(completed.output_text)
            except ProducerOutputError as exc:
                # Rework notes carry the fixed parser message only, never the reply text.
                parse_error = str(exc)
                continue
            self._save(run, "spec", SPEC_NAME, reply.spec_md, completed)
            return self._store.update_run_state(
                run.id, status="running", phase=PHASE_ARCHITECTURE
            )

    def _architecture(self, run: Run, heartbeat: Heartbeat) -> Run | None:
        workflow = _as_planning_workflow(run)
        parse_error: str | None = None
        while True:
            resumed = self._resumable_pass(run, _SPEC_PLAN_STAGE)
            if resumed is not None:
                # The last round's pair passed but the job died before the gate opened.
                return self._after_passing_pair(run, resumed)
            bounce_no = self._open_window_or_fork(run, ROLE_ARCHITECT)
            if bounce_no is None:
                return None
            spec = self._latest_planning_version(run.id, "spec", SPEC_NAME)
            plan = self._latest_planning_version(run.id, "plan", PLAN_NAME)
            notes = self._verdict_notes(run.id, _SPEC_PLAN_STAGE)
            # Rebuilt from stored state every round, so a `revise` after an F-C4 fork (or a
            # restarted job) sends the same report the failing round produced.
            report = self.preflight_latest_spec_plan(run.id)
            if report:
                notes.append(ast_preflight.format_report(report))
            if parse_error is not None:
                notes.append(parse_error)
            prompt = build_architect_prompt(
                workflow=workflow,
                title=run.title,
                brief=self._brief(run),
                scope_globs=self._store.list_run_scope_paths(run.id),
                rework_notes=notes,
                spec_md=spec.content_text if spec is not None else None,
                plan_md=plan.content_text if plan is not None else None,
            )
            heartbeat.assert_active()
            completed = self._spawn(
                run, ROLE_ARCHITECT, ARCHITECT_JSON_SCHEMA, prompt, bounce_no, heartbeat
            )
            try:
                reply = parse_architect_reply(completed.output_text)
            except ProducerOutputError as exc:
                parse_error = str(exc)
                continue
            parse_error = None
            spec_version = self._save(run, "spec", SPEC_NAME, reply.spec_md, completed)
            self._save(run, "plan", PLAN_NAME, reply.plan_md, completed)
            if ast_preflight.check_spec_plan(reply.spec_md, reply.plan_md):
                continue
            return self._after_passing_pair(run, spec_version)

    def _after_passing_pair(self, run: Run, spec_version: ArtifactVersion) -> Run | None:
        """A planning pair passed preflight: on to review if design is approved, else park at
        `design_model` bound to `spec_version`."""
        if self._design_approved(run.id):
            return self._store.update_run_state(
                run.id, status="running", phase=PHASE_SPEC_PLAN_REVIEW
            )
        self._open_checkpoint(
            run,
            kind="design_model",
            question=(
                "Review the design model in the latest spec.md and plan.md. Approve it for"
                " cold review, revise it, or cancel the run?"
            ),
            options=(
                CheckpointOption(ordinal=1, option_key="approve", label="Approve the design"),
                CheckpointOption(ordinal=2, option_key="revise", label="Revise the design"),
                CheckpointOption(ordinal=3, option_key="cancel", label="Cancel the run"),
            ),
            artifact_version_id=spec_version.id,
            status="awaiting_human",
            phase=PHASE_AWAITING_DESIGN_MODEL,
        )
        return None

    def preflight_latest_spec_plan(self, run_id: int) -> ast_preflight.PreflightReport:
        """`check_spec_plan` on the latest planning `spec.md` and `plan.md`; empty before both
        exist. The prompts stage (07) gates on this same pair before `check_prompts`."""
        spec = self._latest_planning_version(run_id, "spec", SPEC_NAME)
        plan = self._latest_planning_version(run_id, "plan", PLAN_NAME)
        if spec is None or plan is None:
            return ()
        return ast_preflight.check_spec_plan(spec.content_text, plan.content_text)

    def _resumable_pass(self, run: Run, stage: _Stage) -> ArtifactVersion | None:
        """The latest primary when the producer's window is exhausted, its last spawn saved the
        stage's files, they pass preflight and no verdict of the stage reviewed them yet; else
        None.

        Only an exhausted window is checked, so the F-C4 fork never opens on a passing round
        that died before its phase write. A window with room left re-spawns as before, and a
        `revise` restarts the window. A version a verdict already reviewed is never resumed: a
        BLOCKED review of it sends the run to the F-C2 fork instead of reviewing it again."""
        window_start = self._window_start(run)
        in_window = self._role_spawns_in_window(run, stage.producer_role, window_start)
        if not bounce_window_exhausted((s.started_at for s in in_window), window_start):
            return None
        last = max(in_window, key=lambda s: (s.started_at, s.id))
        primary = self._latest_primary(run.id, stage)
        if primary is None or primary.created_by_spawn_id != last.id:
            return None
        if stage is _SPEC_PLAN_STAGE:
            plan = self._latest_planning_version(run.id, "plan", PLAN_NAME)
            if plan is None or plan.created_by_spawn_id != last.id:
                return None
            if self.preflight_latest_spec_plan(run.id):
                return None
        elif self._preflight_latest_prompts(run.id):
            return None
        reviewed = self._latest_verdict(run.id, stage.mode)
        if reviewed is not None and reviewed.artifact_version_id == primary.id:
            return None
        return primary

    def _open_window_or_fork(self, run: Run, role: str) -> int | None:
        """This role's spawns in the bounce window (the next `bounce_no`), or None after opening
        the stage fork because the next spawn would exceed the window."""
        window_start = self._window_start(run)
        in_window = self._role_spawns_in_window(run, role, window_start)
        if not bounce_window_exhausted((s.started_at for s in in_window), window_start):
            return len(in_window)
        last = max(in_window, key=lambda s: (s.started_at, s.id))
        saved = any(
            a.created_by_spawn_id == last.id for a in self._store.list_artifacts(run.id)
        )
        stage = _STAGE_BY_ROLE.get(role)
        # The round that needed the extra spawn: a malformed reply saved nothing; a saved
        # version a BLOCKED verdict reviewed was sent back by a `fix` route; any other saved
        # version failed preflight.
        if not saved or stage is None:
            cause, reason = ForkCause.PRODUCER_SCHEMA_EXHAUSTED, "failed its reply schema"
        elif self._blocked_verdict_on_latest(run.id, stage) is not None:
            cause, reason = ForkCause.FIX_WINDOW_EXHAUSTED, "was blocked by its cold review"
        else:
            cause, reason = ForkCause.PREFLIGHT_EXHAUSTED, "failed the AST preflight"
        self._open_fork(
            run,
            cause=cause,
            phase=_STAGE_FORK_PHASE[role],
            question=f"The {role} stage {reason} on its last round after {len(in_window)} spawns.",
            stage=stage,
        )
        return None

    def _open_fork(
        self,
        run: Run,
        *,
        cause: ForkCause,
        phase: str,
        question: str,
        stage: _Stage | None = None,
        signals: Sequence[int] = FORK_SIGNALS,
    ) -> None:
        """Open a stage fork bound to the stage's latest planning primary (`spec.md` for the
        triage and analysis forks), or to None before one exists; options computed once here."""
        if stage is None:
            bound = self._latest_planning_version(run.id, "spec", SPEC_NAME)
            reviews_latest = False
        else:
            bound = self._latest_primary(run.id, stage)
            reviews_latest = self._blocked_verdict_on_latest(run.id, stage) is not None
        options = fork_options(cause, reviews_latest)
        choices = ", ".join(o.option_key for o in options)
        self._open_checkpoint(
            run,
            kind="genuine_fork",
            question=f"[{cause.value}] {question} Decide: {choices}.",
            options=options,
            signals=signals,
            artifact_version_id=bound.id if bound is not None else None,
            status="awaiting_human",
            phase=phase,
        )

    # --- prompts stage -------------------------------------------------------------------------

    def _prompts(self, run: Run, heartbeat: Heartbeat) -> Run | None:
        parse_error: str | None = None
        while True:
            spec, plan = self._prompts_gate(run.id)
            if self._resumable_pass(run, _PROMPTS_STAGE) is not None:
                return self._store.update_run_state(
                    run.id, status="running", phase=PHASE_PROMPTS_REVIEW
                )
            bounce_no = self._open_window_or_fork(run, ROLE_SPELLWRIGHT)
            if bounce_no is None:
                return None
            prompts = self._latest_primary(run.id, _PROMPTS_STAGE)
            notes = self._verdict_notes(run.id, _PROMPTS_STAGE)
            report = self._preflight_latest_prompts(run.id)
            if report:
                notes.append(ast_preflight.format_report(report))
            if parse_error is not None:
                notes.append(parse_error)
            prompt = build_spellwright_prompt(
                title=run.title,
                brief=self._brief(run),
                scope_globs=self._store.list_run_scope_paths(run.id),
                rework_notes=notes,
                spec_md=spec.content_text,
                plan_md=plan.content_text,
                prompts_md=prompts.content_text if prompts is not None else None,
            )
            heartbeat.assert_active()
            completed = self._spawn(
                run, ROLE_SPELLWRIGHT, SPELLWRIGHT_JSON_SCHEMA, prompt, bounce_no, heartbeat
            )
            try:
                reply = parse_spellwright_reply(completed.output_text)
            except ProducerOutputError as exc:
                parse_error = str(exc)
                continue
            parse_error = None
            self._save(run, "prompt", PROMPTS_NAME, reply.prompts_md, completed)
            if ast_preflight.check_prompts(spec.content_text, plan.content_text, reply.prompts_md):
                continue
            return self._store.update_run_state(
                run.id, status="running", phase=PHASE_PROMPTS_REVIEW
            )

    def _prompts_gate(self, run_id: int) -> tuple[ArtifactVersion, ArtifactVersion]:
        """The latest planning `spec.md` and `plan.md`, refusing unless they pass
        `check_spec_plan` (the `check_prompts` precondition), design is approved and the spec
        passed its cold review (no `raised` blocker left on a verdict bound to it)."""
        spec = self._latest_planning_version(run_id, "spec", SPEC_NAME)
        plan = self._latest_planning_version(run_id, "plan", PLAN_NAME)
        if spec is None or plan is None or self.preflight_latest_spec_plan(run_id):
            raise InvalidRequestError(
                "the prompts stage needs a spec.md and plan.md that pass check_spec_plan"
            )
        reviewed = self._latest_verdict(run_id, "spec_plan")
        if (
            not self._design_approved(run_id)
            or reviewed is None
            or reviewed.artifact_version_id != spec.id
            or _raised_blockers(reviewed)
        ):
            raise InvalidRequestError(
                "the prompts stage needs a design-approved spec.md that passed its cold review"
            )
        return spec, plan

    def _preflight_latest_prompts(self, run_id: int) -> ast_preflight.PreflightReport:
        """`check_prompts` on the latest planning `prompts.md`, only after `_prompts_gate` passed
        `check_spec_plan` on the same spec; empty before any `prompts.md` exists."""
        spec, plan = self._prompts_gate(run_id)
        prompts = self._latest_primary(run_id, _PROMPTS_STAGE)
        if prompts is None:
            return ()
        return ast_preflight.check_prompts(
            spec.content_text, plan.content_text, prompts.content_text
        )

    # --- review stages -------------------------------------------------------------------------

    def _review(self, run: Run, stage: _Stage, heartbeat: Heartbeat) -> Run | None:
        primary = self._reviewable_primary(run.id, stage)
        verdict = self._latest_verdict(run.id, stage.mode)
        # A verdict already bound to this version (a job that died after recording it) is
        # reused: every rework saves a new version, so it is never a stale review.
        if verdict is None or verdict.artifact_version_id != primary.id:
            verdict = self._cold_review(run, stage, primary, heartbeat)
        if verdict.decision != "BLOCKED":
            return self._advance(run, stage)
        return self._adjudicate(run, stage, verdict, heartbeat)

    def _reviewable_primary(self, run_id: int, stage: _Stage) -> ArtifactVersion:
        """The latest primary, refusing a review before design approval or of a version that
        failed (or never reached) preflight."""
        if not self._design_approved(run_id):
            raise InvalidRequestError("a cold review never runs before design approval")
        if stage is _SPEC_PLAN_STAGE:
            passed = self._latest_planning_version(
                run_id, "plan", PLAN_NAME
            ) is not None and not self.preflight_latest_spec_plan(run_id)
        else:
            passed = not self._preflight_latest_prompts(run_id)
        primary = self._latest_primary(run_id, stage)
        if primary is None or not passed:
            raise InvalidRequestError(
                f"{stage.primary_name} has no planning version that passed preflight"
            )
        return primary

    def _cold_review(
        self, run: Run, stage: _Stage, primary: ArtifactVersion, heartbeat: Heartbeat
    ) -> VerdictRecord:
        spec = self._latest_planning_version(run.id, "spec", SPEC_NAME)
        plan = self._latest_planning_version(run.id, "plan", PLAN_NAME)
        if spec is None or plan is None:
            raise InvalidRequestError("cold review needs planning spec.md and plan.md")
        texts = {SPEC_NAME: spec.content_text, PLAN_NAME: plan.content_text}
        if stage is _SPEC_PLAN_STAGE:
            texts[TASK_NAME] = compose_cold_task_md(run.title, *self._task_inputs(run.id))
        else:
            texts[PROMPTS_NAME] = primary.content_text
        route = resolve_role_model(
            self._store.get_routing_snapshot(), runtime=run.runtime, role=ROLE_COLD_REVIEWER
        )
        prior = sum(1 for s in self._store.list_spawns(run.id) if s.role == ROLE_COLD_REVIEWER)
        heartbeat.assert_active()
        with tempfile.TemporaryDirectory(dir=str(self._stage_root), prefix="bureau-src-") as d:
            src = Path(d)
            for name, text in texts.items():
                (src / name).write_text(text, encoding="utf-8")
            # Fail-closed: a reviewer spawn that does not complete, or a verdict that fails
            # parsing or the manifest check, raises PacketIntegrityError and fails the run.
            outcome = run_cold_artifact_review(
                run_id=run.id,
                review_mode=stage.mode,
                inputs={name: src / name for name in texts},
                primary_name=stage.primary_name,
                phase=stage.review_phase,
                spawn_runner=self._spawn_runner,
                host=run.runtime,
                configured_model=route.configured_model,
                actual_model=route.actual_model,
                attempt_no=prior + 1,
                override_reason=route.override_reason,
                stage_root=self._stage_root,
            )
        heartbeat.assert_active()
        return self._store.record_verdict(
            run_id=run.id,
            spawn_id=outcome.spawn.record.id,
            review_mode=stage.mode,
            decision=outcome.decision,
            findings=outcome.findings,
            artifact_version_id=primary.id,
            diff_sha=outcome.diff_sha,
        )

    def _adjudicate(
        self, run: Run, stage: _Stage, verdict: VerdictRecord, heartbeat: Heartbeat
    ) -> Run | None:
        """D-8: persist every overrule, then any `fork` opens F-C1, else any `fix` reworks the
        producer, else advance. Only `ConductorOutputError` is retried; F-C6 after that."""
        raised = [f for f in verdict.findings if f.status == "raised"]
        if not any(f.severity == "blocker" for f in raised):
            # A job that died after persisting every overrule: nothing is left to route.
            return self._advance(run, stage)
        reply = None
        for _ in range(CONDUCTOR_ATTEMPTS):
            heartbeat.assert_active()
            try:
                reply = self._conductor.adjudicate(run, stage.mode, raised)
                break
            except ConductorOutputError:
                continue
        heartbeat.assert_active()
        if reply is None:
            self._open_fork(
                run,
                cause=ForkCause.CONDUCTOR_ADJUDICATE_SCHEMA,
                phase=stage.fork_phase,
                question=(
                    f"The Conductor's adjudicate reply on the {stage.mode} review failed its"
                    f" schema {CONDUCTOR_ATTEMPTS} times."
                ),
                stage=stage,
            )
            return None
        overrules = {
            r.code: r.overrule_reason or "" for r in reply.routes if r.route == "overrule"
        }
        if overrules:
            # The store refuses a blank reason; the parser already refused one.
            self._store.overrule_findings(verdict.id, overrules)
        if any(r.route == "fork" for r in reply.routes):
            self._open_fork(
                run,
                cause=ForkCause.ADJUDICATE_FORK,
                phase=stage.fork_phase,
                question=f"The Conductor routed a {stage.mode} blocker to you.",
                stage=stage,
                signals=sorted({n for r in reply.routes for n in r.signals}),
            )
            return None
        if any(r.route == "fix" for r in reply.routes):
            return self._store.update_run_state(
                run.id, status="running", phase=stage.producer_phase
            )
        return self._advance(run, stage)

    def _advance(self, run: Run, stage: _Stage) -> Run:
        return self._store.update_run_state(run.id, status="running", phase=stage.next_phase)

    def _complete(self, run: Run, project: Project) -> None:
        if run.worktree_path is not None:
            self._git.remove_worktree(
                github_repo=project.github_repo, worktree_path=Path(run.worktree_path)
            )
        self._store.update_run_state(
            run.id,
            status="complete",
            phase=PHASE_PLANNING_COMPLETE,
            clear_worktree_path=True,
            closed=True,
        )

    def _spawn(
        self,
        run: Run,
        role: str,
        json_schema: str,
        prompt: str,
        bounce_no: int,
        heartbeat: Heartbeat,
    ) -> CompletedSpawn:
        if run.worktree_path is None:
            raise InvalidRequestError("planning run has no read-only checkout")
        route = resolve_role_model(
            self._store.get_routing_snapshot(),
            runtime=run.runtime,
            role=role,
            bounce_no=bounce_no,
        )
        completed = self._spawn_runner.execute(
            SpawnSpec(
                run_id=run.id,
                role=role,
                host=run.runtime,
                configured_model=route.configured_model,
                actual_model=route.actual_model,
                attempt_no=bounce_no + 1,
                override_reason=route.override_reason,
                is_rework=bounce_no > 0,
                prompt=prompt,
                cwd=Path(run.worktree_path),
                isolated=False,
                read_only=True,
                json_schema=json_schema,
                phase=run.phase,
            )
        )
        # The lease may have gone during the spawn: save, write and open nothing after that.
        heartbeat.assert_active()
        if completed.record.status != "complete":
            raise BureauError(f"{role} spawn ended with status {completed.record.status}")
        return completed

    def _save(
        self, run: Run, kind: ArtifactKind, name: str, text: str, completed: CompletedSpawn
    ) -> ArtifactVersion:
        return self._store.save_artifact(
            run_id=run.id,
            kind=kind,
            name=name,
            content_text=text,
            created_by_spawn_id=completed.record.id,
        )

    # --- stored-state reads --------------------------------------------------------------------

    def _brief(self, run: Run) -> str:
        return compose_task_brief(*self._task_inputs(run.id)) or run.title

    def _latest_planning_version(
        self, run_id: int, kind: ArtifactKind, name: str
    ) -> ArtifactVersion | None:
        versions = [
            a
            for a in self._store.list_artifacts(run_id)
            if a.kind == kind and a.name == name and a.created_by_spawn_id is not None
        ]
        return max(versions, key=lambda a: a.version_no) if versions else None

    def _latest_primary(self, run_id: int, stage: _Stage) -> ArtifactVersion | None:
        return self._latest_planning_version(run_id, stage.primary_kind, stage.primary_name)

    def _latest_verdict(self, run_id: int, mode: PlanningReviewMode) -> VerdictRecord | None:
        of_mode = [v for v in self._store.list_verdicts(run_id) if v.review_mode == mode]
        return max(of_mode, key=lambda v: v.id) if of_mode else None

    def _blocked_verdict_on_latest(self, run_id: int, stage: _Stage) -> VerdictRecord | None:
        """The "verdict reviews latest" rule: the stage's most recent verdict is BLOCKED and
        bound to the stage's latest planning primary version."""
        verdict = self._latest_verdict(run_id, stage.mode)
        primary = self._latest_primary(run_id, stage)
        if verdict is None or primary is None or verdict.decision != "BLOCKED":
            return None
        return verdict if verdict.artifact_version_id == primary.id else None

    def _verdict_notes(self, run_id: int, stage: _Stage) -> list[str]:
        """The still-`raised` blockers of the stage's latest BLOCKED verdict, as one note."""
        verdict = self._latest_verdict(run_id, stage.mode)
        if verdict is None or verdict.decision != "BLOCKED":
            return []
        blockers = _raised_blockers(verdict)
        if not blockers:
            return []
        lines = "\n".join(f"- [{f.code}] {f.anchor_path}: {f.summary}" for f in blockers)
        return [f"The cold {stage.mode} review left these blockers open. Fix each one:\n{lines}"]

    def _latest_checkpoint(self, run_id: int, kind: CheckpointKind) -> Checkpoint | None:
        of_kind = [
            cp for cp in self._store.list_checkpoints(run_id, open_only=False) if cp.kind == kind
        ]
        return max(of_kind, key=lambda cp: cp.seq_no) if of_kind else None

    def _design_approved(self, run_id: int) -> bool:
        latest = self._latest_checkpoint(run_id, "design_model")
        return (
            latest is not None
            and latest.status == "resolved"
            and (latest.decision_text or "").strip().lower() == "approve"
        )

    def _window_start(self, run: Run) -> datetime:
        resolved = [
            cp.resolved_at
            for cp in self._store.list_checkpoints(run.id, open_only=False)
            if cp.status == "resolved" and cp.resolved_at is not None
        ]
        return max(resolved) if resolved else run.created_at

    def _role_spawns_in_window(
        self, run: Run, role: str, start: datetime
    ) -> list[SpawnRecord]:
        return [
            s for s in self._store.list_spawns(run.id) if s.role == role and s.started_at > start
        ]


def _raised_blockers(verdict: VerdictRecord) -> list[FindingRecord]:
    return [f for f in verdict.findings if f.severity == "blocker" and f.status == "raised"]
