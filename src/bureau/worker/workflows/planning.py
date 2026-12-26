"""Planning driver for the `feature` and `execute-plan` workflows: the producer half (FR-3, FR-4).

`drive` loops over planning phases until the run parks at a checkpoint, closes, or raises:

- `queued`: read-only checkout of the base branch for the producers.
- `triage`: one Conductor triage (retried on `ConductorOutputError` only) writes the scope globs;
  a workflow mismatch parks at a `routine` checkpoint (`keep` / `shift`).
- `analysis` (feature) and `architecture`: producer spawns in the read-only checkout. Every parsed
  reply is saved as a new planning version; the Architect's pair must pass `check_spec_plan`.
- `awaiting_*`: the open gate re-parks while the latest checkpoint of the phase's kind is open;
  a decision moves the run on.

A **planning version** is an `artifact_versions` row with `created_by_spawn_id` set. The
interview's `spec.md` drafts share the series but have no spawn, so they are never preflighted,
passed to a builder as an artifact, or bound to a checkpoint; producers see the ratified text
only through the brief.

The bounce window comes from stored state only: it opens at the most recently resolved checkpoint
of any kind (else at run creation) and counts this role's spawns started after it.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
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
    Project,
    Run,
    RunStatus,
    SpawnRecord,
)
from bureau.providers.base import CompletedSpawn, GuaranteedSpawnRunner, SpawnSpec
from bureau.repositories.protocols import Store
from bureau.rules import ast_preflight
from bureau.rules.conductor_schemas import TriageReply, TriageWorkflow
from bureau.rules.interview import compose_task_brief
from bureau.rules.planning import (
    ANALIZER_JSON_SCHEMA,
    ARCHITECT_JSON_SCHEMA,
    CONDUCTOR_ATTEMPTS,
    PHASE_ANALYSIS,
    PHASE_ARCHITECTURE,
    PHASE_AWAITING_ANALYSIS_FORK,
    PHASE_AWAITING_DESIGN_MODEL,
    PHASE_AWAITING_SPEC_PLAN_FORK,
    PHASE_AWAITING_TRIAGE_DECISION,
    PHASE_AWAITING_TRIAGE_FORK,
    PHASE_QUEUED,
    PHASE_SPEC_PLAN_REVIEW,
    PHASE_TRIAGE,
    ForkCause,
    bounce_window_exhausted,
    build_analizer_prompt,
    build_architect_prompt,
    fork_options,
    parse_analizer_reply,
    parse_architect_reply,
)
from bureau.rules.routing import resolve_role_model
from bureau.worker.conductor import Conductor
from bureau.worker.git_ops import GitWorktreeManager

ROLE_ANALIZER: Final = "analizer"
ROLE_ARCHITECT: Final = "architect"
SPEC_NAME: Final = "spec.md"
PLAN_NAME: Final = "plan.md"
FORK_SIGNALS: Final[tuple[int, ...]] = (7,)

_FIRST_PRODUCER_PHASE: Final[dict[TriageWorkflow, str]] = {
    "feature": PHASE_ANALYSIS,
    "execute-plan": PHASE_ARCHITECTURE,
}
_STAGE_FORK_PHASE: Final[dict[str, str]] = {
    ROLE_ANALIZER: PHASE_AWAITING_ANALYSIS_FORK,
    ROLE_ARCHITECT: PHASE_AWAITING_SPEC_PLAN_FORK,
}
# Where a fork's `revise` sends the run.
_FORK_REVISE_PHASE: Final[dict[str, str]] = {
    PHASE_AWAITING_TRIAGE_FORK: PHASE_TRIAGE,
    PHASE_AWAITING_ANALYSIS_FORK: PHASE_ANALYSIS,
    PHASE_AWAITING_SPEC_PLAN_FORK: PHASE_ARCHITECTURE,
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
        if phase == PHASE_SPEC_PLAN_REVIEW:
            raise InvalidRequestError("spec_plan_review lands in prompt 07")
        # shortcut: the prompts and review phases are not driven yet; prompt 07 adds them.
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
                    " Revise to triage again, or cancel the run?"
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
        # shortcut: `accept` is offered only where a verdict reviews the latest version, which
        # needs the review stage; prompt 07 handles it.
        raise InvalidRequestError(f"unsupported fork decision: {decision!r}")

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
            resumed = self._exhausted_window_passing_spec(run)
            if resumed is not None:
                # The last round's pair passed but the job died before the gate opened.
                return self._after_passing_pair(run, resumed)
            bounce_no = self._open_window_or_fork(run, ROLE_ARCHITECT)
            if bounce_no is None:
                return None
            spec = self._latest_planning_version(run.id, "spec", SPEC_NAME)
            plan = self._latest_planning_version(run.id, "plan", PLAN_NAME)
            notes: list[str] = []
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

    def _exhausted_window_passing_spec(self, run: Run) -> ArtifactVersion | None:
        """The latest planning `spec.md` when the Architect's window is exhausted, its last
        spawn saved both files, and `preflight_latest_spec_plan` passes on them; else None.

        Only an exhausted window is checked, so the F-C4 fork never opens on a passing pair. A
        window with room left re-spawns as before, and a `revise` restarts the window, so a
        revised design always gets a fresh Architect round."""
        window_start = self._window_start(run)
        in_window = self._role_spawns_in_window(run, ROLE_ARCHITECT, window_start)
        if not bounce_window_exhausted((s.started_at for s in in_window), window_start):
            return None
        last = max(in_window, key=lambda s: (s.started_at, s.id))
        spec = self._latest_planning_version(run.id, "spec", SPEC_NAME)
        plan = self._latest_planning_version(run.id, "plan", PLAN_NAME)
        if spec is None or plan is None:
            return None
        if spec.created_by_spawn_id != last.id or plan.created_by_spawn_id != last.id:
            return None
        return None if self.preflight_latest_spec_plan(run.id) else spec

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
        # The round that needed the extra spawn: a saved reply failed preflight, else malformed.
        cause = (
            ForkCause.PREFLIGHT_EXHAUSTED
            if role == ROLE_ARCHITECT and saved
            else ForkCause.PRODUCER_SCHEMA_EXHAUSTED
        )
        reason = (
            "failed the AST preflight"
            if cause is ForkCause.PREFLIGHT_EXHAUSTED
            else "failed its reply schema"
        )
        self._open_fork(
            run,
            cause=cause,
            phase=_STAGE_FORK_PHASE[role],
            question=(
                f"The {role} stage {reason} on its last round after {len(in_window)} spawns."
                " Revise to rerun the stage, or cancel the run?"
            ),
        )
        return None

    def _open_fork(
        self,
        run: Run,
        *,
        cause: ForkCause,
        phase: str,
        question: str,
        verdict_reviews_latest: bool = False,
    ) -> None:
        # verdict_reviews_latest stays False until a review stage exists (prompt 07).
        spec = self._latest_planning_version(run.id, "spec", SPEC_NAME)
        self._open_checkpoint(
            run,
            kind="genuine_fork",
            question=f"[{cause.value}] {question}",
            options=fork_options(cause, verdict_reviews_latest),
            signals=FORK_SIGNALS,
            artifact_version_id=spec.id if spec is not None else None,
            status="awaiting_human",
            phase=phase,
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
