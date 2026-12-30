"""`bug-fix` driver, repro stage (run-local R-7, D-7, AC-9).

`drive` runs from the stored phase until the run parks, raises or reaches `coding`:

- `queued`: `setup_delivery` (issue, branch, worktree, draft PR), then phase `repro`.
- `repro`: one read-only Analizer spawn in the run worktree authors a repro command. The worktree
  must then be clean and at the starting HEAD, else `BureauError`. The parsed reply is saved as
  `repro.md`, the command runs only through `sandbox.run_gate` at the starting HEAD, and its
  result is recorded as a `repro` gate run there; the same clean-and-HEAD check follows, else
  `BureauError`. A result `repro_refusal_reason` refuses, or a malformed reply, reworks the
  Analizer: two bounces, then a `genuine_fork` (`retry` / `cancel`) parked in
  `awaiting_repro_adjudication`.
- `awaiting_repro_adjudication`: the host's adjudication handler; `retry` resumes at `repro` with
  a fresh Analizer budget and rework text rebuilt from the latest `repro` gate run.
- A red repro moves the run to `coding`; until the fix stage lands, `coding` refuses.

The starting HEAD is the run's stored `head_sha` after `setup_delivery`: nothing in this stage
commits, so a restart or a `retry` compares against the same commit.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from bureau.exceptions import BureauError, InvalidRequestError, ProducerOutputError
from bureau.models import CheckpointOption, GateRun, Project, Run
from bureau.providers.base import GuaranteedSpawnRunner, SpawnSpec
from bureau.repositories.protocols import Store
from bureau.rules.bug_fix import (
    REPRO_GATE_NAME,
    REPRO_JSON_SCHEMA,
    build_repro_prompt,
    parse_repro_reply,
    render_repro_md,
    repro_refusal_reason,
)
from bureau.rules.routing import resolve_role_model
from bureau.worker.git_ops import GitWorktreeManager
from bureau.worker.sandbox import ExecutionSandbox
from bureau.worker.workflows.build_steps import BuildHost
from bureau.worker.workflows.planning import Heartbeat

MAX_REPRO_BOUNCES: Final = 2
REWORK_LOG_CHARS: Final = 500

PHASE_QUEUED: Final = "queued"
PHASE_REPRO: Final = "repro"
PHASE_AWAITING_REPRO: Final = "awaiting_repro_adjudication"
PHASE_CODING: Final = "coding"
BUG_FIX_PHASES: Final = frozenset({PHASE_QUEUED, PHASE_REPRO, PHASE_AWAITING_REPRO, PHASE_CODING})

ROLE_ANALIZER: Final = "analizer"
REPRO_NAME: Final = "repro.md"
MALFORMED_REASON: Final = "malformed reply"

UNKNOWN_PHASE: Final = "bug-fix run is in a phase this workflow does not own"
FIX_STAGE_PENDING: Final = "bug-fix fix stage pending"
ANALIZER_LEFT_TREE: Final = "analizer left the worktree not clean or moved HEAD"
REPRO_LEFT_TREE: Final = "repro command left the worktree not clean or moved HEAD"

_REPRO_OPTIONS: Final = (
    CheckpointOption(ordinal=1, option_key="retry", label="Ask the Analizer for a new repro"),
    CheckpointOption(ordinal=2, option_key="cancel", label="Cancel run"),
)


class BugFixDriver:
    """Drives one `bug-fix` run from its stored phase until it parks, raises or reaches `coding`."""

    def __init__(
        self,
        store: Store,
        spawn_runner: GuaranteedSpawnRunner,
        git: GitWorktreeManager,
        sandbox: ExecutionSandbox,
        stage_root: Path,
        host: BuildHost,
    ) -> None:
        # No store or git call here: `StepWorker` builds this on a partial store.
        self._store = store
        self._spawn_runner = spawn_runner
        self._git = git
        self._sandbox = sandbox
        self._stage_root = stage_root
        self._host = host

    def drive(self, run: Run, project: Project, heartbeat: Heartbeat) -> None:
        phase = run.phase
        if phase not in BUG_FIX_PHASES:
            raise InvalidRequestError(UNKNOWN_PHASE)
        if phase == PHASE_CODING:
            raise InvalidRequestError(FIX_STAGE_PENDING)

        current = run
        prior_spawns = self._count_repro_spawns(current.id)
        max_attempts = 1 + MAX_REPRO_BOUNCES

        if phase == PHASE_AWAITING_REPRO:
            # The handler writes state (a re-park, or a cancel that removes the worktree).
            heartbeat.assert_active()
            # The handler's feedback is the coder's; the rework text comes from the repro runs.
            proceed, _ = self._host.handle_adjudication_decision(
                current, project, park_phase=PHASE_AWAITING_REPRO
            )
            if not proceed:
                return
            max_attempts = prior_spawns + 1 + MAX_REPRO_BOUNCES
            heartbeat.assert_active()
            current = self._store.update_run_state(
                current.id, status="running", phase=PHASE_REPRO
            )

        if current.phase == PHASE_QUEUED:
            heartbeat.assert_active()
            current = self._host.setup_delivery(current, project)
            # Delivery is git and GitHub work that can outlast the lease.
            heartbeat.assert_active()
            current = self._store.update_run_state(
                current.id, status="running", phase=PHASE_REPRO
            )

        feedback = self._latest_repro_feedback(current) if prior_spawns > 0 else ""
        self._repro(current, heartbeat, max_attempts=max_attempts, feedback=feedback)

    def _repro(self, run: Run, heartbeat: Heartbeat, *, max_attempts: int, feedback: str) -> None:
        worktree, start = _bound(run)
        while True:
            bounce_no = self._count_repro_spawns(run.id)
            route = resolve_role_model(
                self._store.get_routing_snapshot(),
                runtime=run.runtime,
                role=ROLE_ANALIZER,
                bounce_no=bounce_no,
            )
            prompt = build_repro_prompt(run.title, self._host.latest_task_brief(run.id), feedback)
            heartbeat.assert_active()
            completed = self._spawn_runner.execute(
                SpawnSpec(
                    run_id=run.id,
                    role=ROLE_ANALIZER,
                    host=run.runtime,
                    configured_model=route.configured_model,
                    actual_model=route.actual_model,
                    attempt_no=bounce_no + 1,
                    override_reason=route.override_reason,
                    is_rework=bounce_no > 0,
                    prompt=prompt,
                    cwd=worktree,
                    isolated=False,
                    read_only=True,
                    json_schema=REPRO_JSON_SCHEMA,
                    phase=PHASE_REPRO,
                )
            )
            # The lease may have gone during the spawn: save, run and open nothing after that.
            heartbeat.assert_active()
            if completed.record.status != "complete":
                raise BureauError(f"analizer spawn ended with status {completed.record.status}")
            # Checked before parsing, so an Analizer that wrote files fails even on a bad reply.
            self._require_untouched(worktree, start, ANALIZER_LEFT_TREE)

            try:
                spec = parse_repro_reply(completed.output_text)
            except ProducerOutputError as exc:
                # Rework notes carry the fixed parser message only, never the reply text.
                reason = MALFORMED_REASON
                feedback = str(exc)
            else:
                heartbeat.assert_active()
                self._store.save_artifact(
                    run_id=run.id,
                    kind="repro",
                    name=REPRO_NAME,
                    content_text=render_repro_md(spec),
                    created_by_spawn_id=completed.record.id,
                )
                result = self._sandbox.run_gate(worktree, spec.command)
                heartbeat.assert_active()
                self._store.record_gate_run(
                    run_id=run.id,
                    mode="local",
                    head_sha=start,
                    gate_name=REPRO_GATE_NAME,
                    exit_code=result.exit_code,
                    duration_ms=result.duration_ms,
                    log_text=result.log_text,
                )
                self._require_untouched(worktree, start, REPRO_LEFT_TREE)
                refusal = repro_refusal_reason(result.exit_code, result.log_text)
                if refusal is None:
                    heartbeat.assert_active()
                    self._store.update_run_state(run.id, status="running", phase=PHASE_CODING)
                    raise InvalidRequestError(FIX_STAGE_PENDING)
                reason = refusal
                feedback = _rework_text(refusal, result.exit_code, result.log_text)

            used = self._count_repro_spawns(run.id)
            if used >= max_attempts:
                heartbeat.assert_active()
                self._host.open_checkpoint(
                    run,
                    kind="genuine_fork",
                    question=(
                        f"No red repro after {used} Analizer attempt(s) (last: {reason})."
                        " Retry or cancel?"
                    ),
                    options=_REPRO_OPTIONS,
                    signals=(1,),
                    status="awaiting_human",
                    phase=PHASE_AWAITING_REPRO,
                )
                return

    def _require_untouched(self, worktree: Path, start: str, message: str) -> None:
        """`is_worktree_clean` (untracked, non-ignored files count) and HEAD at `start`."""
        if not self._git.is_worktree_clean(worktree) or self._git.read_head_sha(worktree) != start:
            raise BureauError(message)

    def _count_repro_spawns(self, run_id: int) -> int:
        return sum(
            1
            for s in self._store.list_spawns(run_id)
            if s.role == ROLE_ANALIZER and s.phase == PHASE_REPRO
        )

    def _latest_repro_feedback(self, run: Run) -> str:
        """Rework text from the latest `repro` gate run, or "" when it is red or there is none
        (every earlier reply malformed)."""
        runs: list[GateRun] = [
            g for g in self._store.list_gate_runs(run.id) if g.gate_name == REPRO_GATE_NAME
        ]
        if not runs:
            return ""
        latest = max(runs, key=lambda g: g.id)
        reason = repro_refusal_reason(latest.exit_code, latest.log_text)
        if reason is None:
            return ""
        return _rework_text(reason, latest.exit_code, latest.log_text)


def _rework_text(reason: str, exit_code: int, log_text: str) -> str:
    return (
        f"The last repro command did not reproduce the bug: {reason} (exit {exit_code})."
        f" The last {REWORK_LOG_CHARS} characters of its log:\n{log_text[-REWORK_LOG_CHARS:]}"
    )


def _bound(run: Run) -> tuple[Path, str]:
    """The run worktree and the starting HEAD every repro check compares against."""
    if run.worktree_path is None or run.head_sha is None:
        raise InvalidRequestError("run missing worktree_path or head_sha for bug-fix")
    return Path(run.worktree_path), run.head_sha
