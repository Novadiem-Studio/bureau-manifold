"""`bug-fix` driver (run-local R-7, R-8, D-7, AC-9, AC-10).

`drive` runs from the stored phase until the run parks, raises or reaches the merge checkpoint:

- `queued`: `setup_delivery` (issue, branch, worktree, draft PR), then phase `repro`.
- `repro`: one read-only Analizer spawn in the run worktree authors a repro command. The worktree
  must then be clean and at the starting HEAD, else `BureauError`. The parsed reply is saved as
  `repro.md`, the command runs only through `sandbox.run_gate` at the starting HEAD, and its
  result is recorded as a `repro` gate run there; the same clean-and-HEAD check follows, else
  `BureauError`. A result `repro_refusal_reason` refuses, or a malformed reply, reworks the
  Analizer: two bounces, then a `genuine_fork` (`retry` / `cancel`) parked in
  `awaiting_repro_adjudication`. A resume in `repro` whose latest `repro` run at the starting HEAD
  is already red, with `repro.md` saved, goes straight to `coding` (a restart after the red run
  was recorded but before `coding` was written).
- `awaiting_repro_adjudication`: the host's adjudication handler; `retry` resumes at `repro` with
  a fresh Analizer budget and rework text rebuilt from the latest `repro` gate run.
- `coding`: the host's coder pass with the repro as `extra_context`. No coder spawns without a
  red `repro` run on record; a resume in `coding` without one goes back to `repro`.
- `local_gates`: the host's project gates, a clean-and-HEAD check (gate leftovers), the repro at
  HEAD recorded as `repro`, the same check again (repro leftovers). Either check failing raises
  `BureauError`. A red gate or a repro that does not exit 0 bounces the coder.
- `cold_review`: `diff.patch` (an isolated `capture_range_diff(base_sha, HEAD)`, saved as a new
  `diff.patch` version at HEAD), `task.md`, `repro.md` and `red_green.md` through
  `run_cold_diff_review`; the `build_diff` verdict is bound to that saved version.
  BLOCKED bounces the coder. A pass opens the host's merge checkpoint.
- `awaiting_adjudication` (coder bounces exhausted): `retry` resumes at `coding` with the coder
  budget reset as in `build-review-cold`.
- `awaiting_merge_approval`: the host's merge decision with `terminal_check`:
  `verify_terminal_pairing` with the project gates (or `git-diff-check`) plus `repro`.

The starting HEAD is the run's stored `head_sha` through the repro stage, which never commits.
Once the coder commits, it is the `head_sha` of the earliest `repro` gate run: every repro-stage
run is recorded there, and the fix stage records only at commits the coder made after it.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Final

from bureau.exceptions import BureauError, InvalidRequestError, ProducerOutputError
from bureau.models import CheckpointOption, GateRun, Project, Run
from bureau.providers.base import GuaranteedSpawnRunner, SpawnSpec
from bureau.repositories.protocols import Store
from bureau.rules.bug_fix import (
    REPRO_GATE_NAME,
    REPRO_JSON_SCHEMA,
    ReproSpec,
    build_repro_prompt,
    coder_repro_context,
    compose_red_green_md,
    is_red,
    parse_repro_md,
    parse_repro_reply,
    render_repro_md,
    repro_refusal_reason,
)
from bureau.rules.pairing import PASSING_DECISIONS, verify_terminal_pairing
from bureau.rules.routing import resolve_role_model
from bureau.worker.git_ops import GitWorktreeManager
from bureau.worker.sandbox import ExecutionSandbox
from bureau.worker.stager import run_cold_diff_review
from bureau.worker.workflows.build_steps import BuildHost
from bureau.worker.workflows.planning import Heartbeat

MAX_REPRO_BOUNCES: Final = 2
# Same budget as `build-review-cold` (`runner.MAX_CODER_BOUNCES`); not imported from `runner`,
# which imports this module.
MAX_CODER_BOUNCES: Final = 2
REWORK_LOG_CHARS: Final = 500

PHASE_QUEUED: Final = "queued"
PHASE_REPRO: Final = "repro"
PHASE_AWAITING_REPRO: Final = "awaiting_repro_adjudication"
PHASE_CODING: Final = "coding"
PHASE_LOCAL_GATES: Final = "local_gates"
PHASE_COLD_REVIEW: Final = "cold_review"
PHASE_AWAITING_ADJUDICATION: Final = "awaiting_adjudication"
PHASE_AWAITING_MERGE: Final = "awaiting_merge_approval"
BUG_FIX_PHASES: Final = frozenset(
    {
        PHASE_QUEUED,
        PHASE_REPRO,
        PHASE_AWAITING_REPRO,
        PHASE_CODING,
        PHASE_LOCAL_GATES,
        PHASE_COLD_REVIEW,
        PHASE_AWAITING_ADJUDICATION,
        PHASE_AWAITING_MERGE,
    }
)
_FIX_ENTRY_PHASES: Final = frozenset(
    {PHASE_CODING, PHASE_LOCAL_GATES, PHASE_COLD_REVIEW, PHASE_AWAITING_ADJUDICATION}
)

ROLE_ANALIZER: Final = "analizer"
REPRO_NAME: Final = "repro.md"
RED_GREEN_NAME: Final = "red_green.md"
NO_GATES_GATE_NAME: Final = "git-diff-check"
MALFORMED_REASON: Final = "malformed reply"

UNKNOWN_PHASE: Final = "bug-fix run is in a phase this workflow does not own"
NO_RED_REPRO: Final = "bug-fix run has no red repro on record"
NO_GREEN_REPRO: Final = "bug-fix run has no green repro at HEAD"
NO_DIFF_AT_HEAD: Final = "bug-fix run has no diff.patch bound to HEAD"
ANALIZER_LEFT_TREE: Final = "analizer left the worktree not clean or moved HEAD"
REPRO_LEFT_TREE: Final = "repro command left the worktree not clean or moved HEAD"
GATES_LEFT_TREE: Final = "project gates left the worktree not clean or moved HEAD"

REVIEW_RULES: Final = (
    "Block when the red log in `red_green.md` does not show the stated expected failure.\n"
    "Block when the diff adds no regression test.\n"
)

_REPRO_OPTIONS: Final = (
    CheckpointOption(ordinal=1, option_key="retry", label="Ask the Analizer for a new repro"),
    CheckpointOption(ordinal=2, option_key="cancel", label="Cancel run"),
)


class _Bounce(Exception):
    """A fix-stage step failed in a way the coder can fix: rework notes and the park text."""

    def __init__(
        self, feedback: str, question: str, *, attempts_label: str = "coder attempt(s)"
    ) -> None:
        super().__init__(question)
        self.feedback = feedback
        self.question = question
        self.attempts_label = attempts_label


class BugFixDriver:
    """Drives one `bug-fix` run from its stored phase until it parks, closes or raises."""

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

    # --- driving ---------------------------------------------------------------------------------

    def drive(self, run: Run, project: Project, heartbeat: Heartbeat) -> None:
        phase = run.phase
        if phase not in BUG_FIX_PHASES:
            raise InvalidRequestError(UNKNOWN_PHASE)
        if phase == PHASE_AWAITING_MERGE:
            heartbeat.assert_active()
            # The host's SHA binding and HEAD-drift guards run first, then `terminal_check`.
            self._host.handle_merge_decision(
                run, project, heartbeat=heartbeat, terminal_check=self.terminal_check
            )
            return

        current = run
        if phase in _FIX_ENTRY_PHASES:
            prior_coder = self._host.count_prior_coder_spawns(current.id)
            max_coder = 1 + MAX_CODER_BOUNCES
            feedback_notes = (
                self._host.latest_failure_feedback(current)
                if phase == PHASE_CODING and prior_coder > 0
                else ""
            )
            if phase == PHASE_AWAITING_ADJUDICATION:
                # The handler writes state (a re-park, or a cancel that removes the worktree).
                heartbeat.assert_active()
                proceed, feedback_notes = self._host.handle_adjudication_decision(
                    current, project
                )
                if not proceed:
                    return
                max_coder = prior_coder + 1 + MAX_CODER_BOUNCES
                heartbeat.assert_active()
                current = self._store.update_run_state(
                    current.id, status="running", phase=PHASE_CODING
                )
            if self._red_at_start(current.id) is not None:
                self._fix(
                    current, project, heartbeat, max_attempts=max_coder, feedback=feedback_notes
                )
                return
            if current.phase != PHASE_CODING:
                raise BureauError(NO_RED_REPRO)
            # No coder without a red repro: back to the repro stage, which never commits.
            heartbeat.assert_active()
            current = self._store.update_run_state(
                current.id, status="running", phase=PHASE_REPRO
            )

        prior_spawns = self._count_repro_spawns(current.id)
        max_attempts = 1 + MAX_REPRO_BOUNCES

        if current.phase == PHASE_AWAITING_REPRO:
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

        coding: Run | None
        if self._red_already_recorded(current):
            worktree, start = _bound(current)
            # The restart may have come between the red run and its tree check.
            self._require_untouched(worktree, start, REPRO_LEFT_TREE)
            heartbeat.assert_active()
            coding = self._store.update_run_state(
                current.id, status="running", phase=PHASE_CODING
            )
        else:
            feedback = self._latest_repro_feedback(current) if prior_spawns > 0 else ""
            coding = self._repro(current, heartbeat, max_attempts=max_attempts, feedback=feedback)
        if coding is None:
            return
        self._fix(coding, project, heartbeat, max_attempts=1 + MAX_CODER_BOUNCES, feedback="")

    # --- repro stage -----------------------------------------------------------------------------

    def _repro(
        self, run: Run, heartbeat: Heartbeat, *, max_attempts: int, feedback: str
    ) -> Run | None:
        """The run in `coding` after a red repro, or `None` once parked at the repro fork."""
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
                    return self._store.update_run_state(
                        run.id, status="running", phase=PHASE_CODING
                    )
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
                return None

    # --- fix stage -------------------------------------------------------------------------------

    def _fix(
        self,
        run: Run,
        project: Project,
        heartbeat: Heartbeat,
        *,
        max_attempts: int,
        feedback: str,
    ) -> None:
        """From `coding`, `local_gates` or `cold_review` to the merge checkpoint or a park."""
        current = run
        while True:
            heartbeat.assert_active()
            try:
                if current.phase == PHASE_CODING:
                    current = self._coding(current, project, heartbeat, feedback)
                if current.phase == PHASE_LOCAL_GATES:
                    current = self._local_gates(current, project, heartbeat)
                self._cold_review(current, heartbeat)
            except _Bounce as bounce:
                used = self._host.count_prior_coder_spawns(current.id)
                if used >= max_attempts:
                    heartbeat.assert_active()
                    self._host.park_for_human_escalation(
                        current,
                        question=(
                            f"{bounce.question} after {used} {bounce.attempts_label}."
                            " Retry or cancel?"
                        ),
                    )
                    return
                heartbeat.assert_active()
                current = self._store.update_run_state(current.id, phase=PHASE_CODING)
                feedback = bounce.feedback
                continue

            heartbeat.assert_active()
            # Binds the latest `diff.patch`: the reviewed version the verdict above is bound to.
            self._host.open_merge_checkpoint(current, project)
            return

    def _coding(self, run: Run, project: Project, heartbeat: Heartbeat, feedback: str) -> Run:
        """One coder pass with the repro as context; the run in `local_gates`, or `_Bounce`."""
        repro_md = self._repro_md(run.id)
        bounce_no = self._host.count_prior_coder_spawns(run.id)
        heartbeat.assert_active()
        current, dirty_error = self._host.run_coder_pass(
            run,
            project,
            bounce_no=bounce_no,
            feedback_notes=feedback,
            extra_context=coder_repro_context(repro_md),
        )
        heartbeat.assert_active()
        if dirty_error:
            raise _Bounce(
                f"Fix uncommitted working-tree state:\n{dirty_error}",
                "Coder left uncommitted files",
                attempts_label="attempt(s)",
            )
        return current

    def _local_gates(self, run: Run, project: Project, heartbeat: Heartbeat) -> Run:
        """Project gates, then the repro at HEAD, each followed by a clean-and-HEAD check. The
        run in `cold_review`, or `_Bounce` when a gate is red or the repro does not exit 0."""
        worktree, head = _bound(run)
        spec = parse_repro_md(self._repro_md(run.id))
        heartbeat.assert_active()
        gates_ok, gate_summary = self._host.run_local_gates(run, project)
        heartbeat.assert_active()
        self._require_untouched(worktree, head, GATES_LEFT_TREE)
        result = self._sandbox.run_gate(worktree, spec.command)
        heartbeat.assert_active()
        self._store.record_gate_run(
            run_id=run.id,
            mode="local",
            head_sha=head,
            gate_name=REPRO_GATE_NAME,
            exit_code=result.exit_code,
            duration_ms=result.duration_ms,
            log_text=result.log_text,
        )
        self._require_untouched(worktree, head, REPRO_LEFT_TREE)

        failures: list[str] = []
        if not gates_ok:
            failures.append(f"Fix failing local gate(s):\n{gate_summary}")
        # Green is exit 0 exactly: a timeout at HEAD is neither red nor green.
        if result.exit_code != 0:
            failures.append(
                f"The repro command still fails at HEAD (exit {result.exit_code}). The last"
                f" {REWORK_LOG_CHARS} characters of its log:\n{result.log_text[-REWORK_LOG_CHARS:]}"
            )
        if failures:
            raise _Bounce(
                "\n\n".join(failures), f"Local gates or the repro failed at HEAD {head[:8]}"
            )
        heartbeat.assert_active()
        return self._store.update_run_state(run.id, phase=PHASE_COLD_REVIEW)

    def _cold_review(self, run: Run, heartbeat: Heartbeat) -> None:
        """The four-file evidence review at HEAD; returns on a pass, `_Bounce` on BLOCKED.

        The reviewer reads an isolated `capture_range_diff(base_sha, HEAD)`, never the coder
        pass's `capture_diff` patch: diff attributes, a textconv driver or colour config the
        coder wrote into the shared repo would reshape that one. The reviewed text is saved as
        a new `diff.patch` version at HEAD and the verdict binds to it, so the merge checkpoint
        (which binds the latest `diff.patch`) binds the bytes the reviewer read."""
        worktree, head = _bound(run)
        if run.base_sha is None:
            raise InvalidRequestError("run missing base_sha for bug-fix review")
        repro_md = self._repro_md(run.id)
        spec = parse_repro_md(repro_md)
        red = self._red_at_start(run.id)
        if red is None:
            raise BureauError(NO_RED_REPRO)
        green = self._latest_repro_at(run.id, head)
        if green is None or green.exit_code != 0:
            raise BureauError(NO_GREEN_REPRO)
        diff_art = self._store.get_artifact(run.id, kind="diff", name="diff.patch")
        if diff_art is None or diff_art.git_head_sha != head:
            raise BureauError(NO_DIFF_AT_HEAD)
        # Read at the stored HEAD by SHA, whatever the worktree's HEAD is now.
        review_snap = self._git.capture_range_diff(worktree, base_sha=run.base_sha, head_sha=head)

        route = resolve_role_model(
            self._store.get_routing_snapshot(), runtime=run.runtime, role="cold_reviewer"
        )
        prior_reviews = sum(
            1 for s in self._store.list_spawns(run.id) if s.role == "cold_reviewer"
        )
        texts = {
            # Saved below as the artifact the verdict binds, so the two are the same text.
            "diff.patch": review_snap.diff_text,
            "task.md": f"{self._host.cold_task_markdown(run).rstrip()}\n\n{REVIEW_RULES}",
            REPRO_NAME: repro_md,
            RED_GREEN_NAME: _red_green(spec, red, green),
        }
        with tempfile.TemporaryDirectory(dir=str(self._stage_root), prefix="bureau-src-") as src_d:
            src_dir = Path(src_d)
            inputs: dict[str, Path] = {}
            for name, text in texts.items():
                (src_dir / name).write_text(text, encoding="utf-8")
                inputs[name] = src_dir / name
            heartbeat.assert_active()
            outcome = run_cold_diff_review(
                run_id=run.id,
                inputs=inputs,
                spawn_runner=self._spawn_runner,
                host=run.runtime,
                configured_model=route.configured_model,
                actual_model=route.actual_model,
                attempt_no=prior_reviews + 1,
                override_reason=route.override_reason,
                stage_root=self._stage_root,
                phase=PHASE_COLD_REVIEW,
            )
        heartbeat.assert_active()
        reviewed = self._store.save_artifact(
            run_id=run.id,
            kind="diff",
            name="diff.patch",
            content_text=review_snap.diff_text,
            git_base_sha=review_snap.base_sha,
            git_head_sha=head,
        )
        verdict = self._store.record_verdict(
            run_id=run.id,
            spawn_id=outcome.spawn.record.id,
            review_mode="build_diff",
            decision=outcome.decision,
            findings=outcome.findings,
            artifact_version_id=reviewed.id,
            git_head_sha=head,
            diff_sha=outcome.diff_sha,
        )
        if verdict.decision in PASSING_DECISIONS:
            return
        summary = "\n".join(
            f"- [{f.code}] ({f.severity}) {f.anchor_path}: {f.summary}" for f in verdict.findings
        )
        raise _Bounce(
            f"Address Cold Challenger blocker(s):\n{summary}", "Cold Challenger blocked diff"
        )

    def terminal_check(self, run: Run, project: Project) -> None:
        """The merge decision's check: `FR-7` pairing at HEAD with `repro` among the gates. With
        no project gates the local gate is `git-diff-check`, named so the list is never empty
        (an empty list would fall back to the any-green rule)."""
        if run.head_sha is None:
            raise InvalidRequestError("run missing head_sha for bug-fix merge")
        gate_names = [g.name for g in project.gates] or [NO_GATES_GATE_NAME]
        verify_terminal_pairing(
            head_sha=run.head_sha,
            required_gate_names=[*gate_names, REPRO_GATE_NAME],
            gate_runs=self._store.list_gate_runs(run.id, head_sha=run.head_sha),
            verdicts=self._store.list_verdicts(run.id, git_head_sha=run.head_sha),
        )

    # --- records ---------------------------------------------------------------------------------

    def _require_untouched(self, worktree: Path, head: str, message: str) -> None:
        """`is_worktree_clean` (untracked, non-ignored files count) and HEAD at `head`."""
        if not self._git.is_worktree_clean(worktree) or self._git.read_head_sha(worktree) != head:
            raise BureauError(message)

    def _count_repro_spawns(self, run_id: int) -> int:
        return sum(
            1
            for s in self._store.list_spawns(run_id)
            if s.role == ROLE_ANALIZER and s.phase == PHASE_REPRO
        )

    def _repro_runs(self, run_id: int) -> list[GateRun]:
        return [
            g
            for g in self._store.list_gate_runs(run_id)
            if g.gate_name == REPRO_GATE_NAME and g.mode == "local"
        ]

    def _latest_repro_at(self, run_id: int, head_sha: str) -> GateRun | None:
        runs = [g for g in self._repro_runs(run_id) if g.head_sha == head_sha]
        return max(runs, key=lambda g: g.id) if runs else None

    def _red_at_start(self, run_id: int) -> GateRun | None:
        """The latest `repro` run at the starting HEAD (the earliest run's commit) when it is
        red, else `None`. A red run ends the repro stage, so once red it stays the latest there;
        a still-red run at a later coder commit is never mistaken for it."""
        runs = self._repro_runs(run_id)
        if not runs:
            return None
        start = min(runs, key=lambda g: g.id).head_sha
        latest = self._latest_repro_at(run_id, start)
        if latest is None or not is_red(latest.exit_code, latest.log_text):
            return None
        return latest

    def _red_already_recorded(self, run: Run) -> bool:
        """In `repro`: the latest `repro` run at the run's HEAD is red and `repro.md` is saved."""
        if run.phase != PHASE_REPRO or run.head_sha is None:
            return False
        latest = self._latest_repro_at(run.id, run.head_sha)
        if latest is None or not is_red(latest.exit_code, latest.log_text):
            return False
        return self._store.get_artifact(run.id, kind="repro", name=REPRO_NAME) is not None

    def _repro_md(self, run_id: int) -> str:
        art = self._store.get_artifact(run_id, kind="repro", name=REPRO_NAME)
        if art is None:
            raise BureauError(NO_RED_REPRO)
        return art.content_text

    def _latest_repro_feedback(self, run: Run) -> str:
        """Rework text from the latest `repro` gate run, or "" when it is red or there is none
        (every earlier reply malformed)."""
        runs = self._repro_runs(run.id)
        if not runs:
            return ""
        latest = max(runs, key=lambda g: g.id)
        reason = repro_refusal_reason(latest.exit_code, latest.log_text)
        if reason is None:
            return ""
        return _rework_text(reason, latest.exit_code, latest.log_text)


def _red_green(spec: ReproSpec, red: GateRun, green: GateRun) -> str:
    return compose_red_green_md(
        command=spec.command,
        expected_failure=spec.expected_failure,
        red_sha=red.head_sha,
        red_exit=red.exit_code,
        red_log=red.log_text,
        green_sha=green.head_sha,
        green_exit=green.exit_code,
        green_log=green.log_text,
    )


def _rework_text(reason: str, exit_code: int, log_text: str) -> str:
    return (
        f"The last repro command did not reproduce the bug: {reason} (exit {exit_code})."
        f" The last {REWORK_LOG_CHARS} characters of its log:\n{log_text[-REWORK_LOG_CHARS:]}"
    )


def _bound(run: Run) -> tuple[Path, str]:
    """The run worktree and its stored HEAD: the starting HEAD in the repro stage, the coder's
    commit in the fix stage."""
    if run.worktree_path is None or run.head_sha is None:
        raise InvalidRequestError("run missing worktree_path or head_sha for bug-fix")
    return Path(run.worktree_path), run.head_sha
