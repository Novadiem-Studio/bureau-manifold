"""Burst-and-park deterministic StepWorker driving `build-review-cold` (FR-2..FR-9, AC-3).

Lifecycle of `build-review-cold`:
1. Reaps any expired leases (`reap_expired_leases`), claims at most one `worker_jobs` row via
   `FOR UPDATE SKIP LOCKED`, and starts a background `_LeaseHeartbeat` thread that renews the lease
   throughout synchronous coder/gate/cold-review spawns.
2. Drains queued `commands` (`cancel`, `pause`, `resume`, `set_full_tilt`, `shift_workflow`,
   `checkpoint_decide`).
3. `queued` -> `setup_delivery`: ensure issue, create isolated worktree + `[skip ci]` commit,
   push branch, open draft PR (`Closes #<issue>`).
4. `coding`: resolve coder model (escalating on bounce 1..2), invoke coder via
   `GuaranteedSpawnRunner`, verify worktree is clean (`git status --porcelain`), snapshot diff into
   `artifact_versions`, push `refs/backup/<branch>`.
5. `local_gates`: execute committed `ProjectGate` commands at `head_sha` in a scrubbed env,
   classify `S1..S5` surfaces, record `gate_runs`. Bounce to `coding` (up to `max_bounces`) or
   raise `genuine_fork` (`awaiting_adjudication`) on failure.
6. `cold_review`: stage `<tempdir>/bureau-pkt-*` outside Git trees via `run_cold_diff_review`
   (locked `strong` reviewer floor), record `verdicts` + `findings`. Bounce on `BLOCKED` or push PR
   head, create `external_action` merge checkpoint (`approve` / `hold`) bound to the diff artifact,
   mark run `awaiting_human`, complete `worker_jobs` row (fenced by `worker_id`, automatically
   re-enqueuing if mid-lease commands arrived), and exit with 0 open processes.
7. `awaiting_merge_approval`: on `checkpoint_decide` (`approve`), verify `artifact_version_id`
   binds `head_sha` and `verify_terminal_pairing` passes, merge with `merge_method="merge"`, delete
   backup ref, remove worktree, and mark run `complete`.
"""

from __future__ import annotations

import tempfile
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import cast

from bureau.exceptions import BureauError, ConflictError, InvalidRequestError
from bureau.models import (
    Checkpoint,
    CheckpointKind,
    CheckpointOption,
    Command,
    Project,
    Run,
    RunStatus,
    WorkflowId,
)
from bureau.providers.base import (
    GuaranteedSpawnRunner,
    RuntimeProvider,
    SpawnSpec,
    ThirdPartyPolicy,
)
from bureau.providers.webhook_notifier import NullWebhookNotifier, WebhookNotifier
from bureau.repositories.protocols import Store
from bureau.rules.interview import INTAKE_PHASES, compose_cold_task_md, compose_task_brief
from bureau.rules.pairing import verify_terminal_pairing
from bureau.rules.risk_surfaces import classify_risk_surfaces
from bureau.rules.routing import resolve_role_model
from bureau.worker.conductor import Conductor
from bureau.worker.git_ops import GitWorktreeManager
from bureau.worker.github_delivery import DeliveryTransport
from bureau.worker.sandbox import (
    ExecutionSandbox,
    LocalSubprocessSandbox,
    SandboxedRuntimeProvider,
)
from bureau.worker.stager import run_cold_diff_review
from bureau.worker.workflows.bug_fix import BugFixDriver
from bureau.worker.workflows.bureau_lite import BureauLiteDriver
from bureau.worker.workflows.code_review import REVIEW_WORKFLOW, CodeReviewDriver
from bureau.worker.workflows.planning import Heartbeat, PlanningDriver

MAX_CODER_BOUNCES = 2
PLANNING_WORKFLOWS = frozenset({"feature", "execute-plan"})
VALID_WORKFLOWS = frozenset(
    {"feature", "execute-plan", "bureau-lite", "build-review-cold", "bug-fix", "code-review"}
)


class LeaseLostError(ConflictError):
    """Raised when a worker loses ownership of its active `worker_jobs` lease."""


class _LeaseHeartbeat:
    """Background daemon heartbeat renewing `worker_jobs` lease while a step executes."""

    def __init__(
        self, store: Store, *, job_id: int, worker_id: str, lease_seconds: int
    ) -> None:
        self._store = store
        self._job_id = job_id
        self._worker_id = worker_id
        self._lease_seconds = lease_seconds
        self._interval = max(0.5, lease_seconds / 3.0)
        self._stop = threading.Event()
        self._lost = threading.Event()
        self._thread = threading.Thread(
            target=self._run,
            name=f"bureau-lease-{job_id}",
            daemon=True,
        )

    def start(self) -> None:
        if self._lease_seconds > 0:
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def assert_active(self) -> None:
        if self._lost.is_set():
            raise LeaseLostError(f"worker {self._worker_id} lost lease on job {self._job_id}")

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                ok = self._store.renew_job_lease(
                    self._job_id,
                    worker_id=self._worker_id,
                    lease_seconds=self._lease_seconds,
                )
            except Exception:
                ok = False
            if not ok:
                self._lost.set()
                return


def project_third_party_policy(store: Store) -> ThirdPartyPolicy:
    """The stored `allow_third_party_review` flag of a run's project, read on each call.

    Read per metered spawn, never cached, so a flag flipped mid-run applies to the next spawn.
    A missing run or project denies.
    """

    def _allows(run_id: int) -> bool:
        run = store.get_run_by_id(run_id)
        if run is None:
            return False
        project = store.get_project_by_slug(run.project_slug)
        if project is None:
            return False
        return project.allow_third_party_review

    return _allows


@contextmanager
def _active_lease_heartbeat(
    store: Store, *, job_id: int, worker_id: str, lease_seconds: int
) -> Iterator[_LeaseHeartbeat]:
    hb = _LeaseHeartbeat(
        store, job_id=job_id, worker_id=worker_id, lease_seconds=lease_seconds
    )
    hb.start()
    try:
        yield hb
    finally:
        hb.stop()


class StepWorker:
    def __init__(
        self,
        *,
        worker_id: str,
        store: Store,
        provider: RuntimeProvider,
        git_manager: GitWorktreeManager,
        delivery: DeliveryTransport,
        stage_root: Path | None = None,
        lease_seconds: int = 300,
        sandbox: ExecutionSandbox | None = None,
        notifier: WebhookNotifier | None = None,
    ) -> None:
        self._worker_id = worker_id
        self._store = store
        self._notifier: WebhookNotifier = (
            notifier if notifier is not None else NullWebhookNotifier()
        )
        self._sandbox: ExecutionSandbox = (
            sandbox if sandbox is not None else LocalSubprocessSandbox(git_manager)
        )
        # Coder and cold-reviewer spawns both reach the provider through the sandbox.
        self._spawn_runner = GuaranteedSpawnRunner(
            store,
            SandboxedRuntimeProvider(self._sandbox, provider),
            third_party_policy=project_third_party_policy(store),
        )
        self._git = git_manager
        self._delivery = delivery
        self._stage_root = stage_root or Path(tempfile.gettempdir())
        self._lease_seconds = lease_seconds
        # The lease heartbeat of the step in flight (`step_once` sets and clears it), so
        # `_run_local_gates` can check the lease between gate rows without a wider signature.
        self._active_heartbeat: Heartbeat | None = None
        # No store call here: construction stays side-effect free.
        self._planning = PlanningDriver(
            store,
            self._spawn_runner,
            git_manager,
            self._stage_root,
            Conductor(self._spawn_runner, store, self._stage_root),
            self._open_checkpoint,
            self._task_inputs,
        )
        self._bureau_lite = BureauLiteDriver(
            store, self._spawn_runner, git_manager, self._stage_root, self
        )
        self._code_review = CodeReviewDriver(
            store, self._spawn_runner, git_manager, self._stage_root, self._task_inputs
        )
        self._bug_fix = BugFixDriver(
            store, self._spawn_runner, git_manager, self._sandbox, self._stage_root, self
        )

    def step_once(self) -> bool:
        """Reap expired leases, then claim and process at most one pending `worker_jobs` row."""
        self._store.reap_expired_leases()
        leased = self._store.claim_next_job(
            worker_id=self._worker_id, lease_seconds=self._lease_seconds
        )
        if leased is None:
            return False

        with _active_lease_heartbeat(
            self._store,
            job_id=leased.job_id,
            worker_id=self._worker_id,
            lease_seconds=self._lease_seconds,
        ) as heartbeat:
            self._active_heartbeat = heartbeat
            try:
                run = self._store.get_run_by_id(leased.run_id)
                if run is None:
                    self._store.complete_job(leased.job_id, worker_id=self._worker_id)
                    return True

                if run.phase in INTAKE_PHASES:
                    # Park a stray job for a run still in intake, before the inbox drain (which
                    # would flip awaiting_human to running). Plain complete_job would re-enqueue
                    # forever on the unprocessed dispatch; grill approval enqueues the real job.
                    self._store.complete_job(
                        leased.job_id, worker_id=self._worker_id, requeue_unprocessed=False
                    )
                    # Approval may have committed while this stray job was leased: its enqueue
                    # was then a no-op on the partial unique index, leaving the approved run with
                    # no job. Re-read after completing and enqueue if intake is over; the same
                    # index makes this a no-op when approval's job already exists.
                    fresh = self._store.get_run_by_id(leased.run_id)
                    if fresh is not None and fresh.phase not in INTAKE_PHASES:
                        self._store.enqueue_job(leased.run_id)
                    return True

                project = self._store.get_project_by_slug(run.project_slug)
                if project is None:
                    raise InvalidRequestError(f"missing project {run.project_slug}")

                run = self._apply_inbox_commands(run)
                if run.status in ("paused", "cancelled", "complete", "failed"):
                    if run.status == "cancelled" and run.worktree_path is not None:
                        self._git.remove_worktree(
                            github_repo=project.github_repo,
                            worktree_path=Path(run.worktree_path),
                        )
                        self._store.update_run_state(run.id, clear_worktree_path=True)
                    self._store.complete_job(leased.job_id, worker_id=self._worker_id)
                    return True

                if run.workflow in PLANNING_WORKFLOWS:
                    self._planning.drive(run, project, heartbeat)
                elif run.workflow == "bureau-lite":
                    self._bureau_lite.drive(run, project, heartbeat)
                elif run.workflow == "code-review":
                    self._code_review.drive(run, project, heartbeat)
                elif run.workflow == "bug-fix":
                    self._bug_fix.drive(run, project, heartbeat)
                else:
                    self._drive_build_review_cold(run, project, heartbeat=heartbeat)
                heartbeat.assert_active()
                self._store.complete_job(leased.job_id, worker_id=self._worker_id)
                return True
            except LeaseLostError:
                return True
            except BureauError as exc:
                if self._store.fail_job(leased.job_id, str(exc), worker_id=self._worker_id):
                    self._store.update_run_state(
                        leased.run_id, status="failed", phase="failed", closed=True
                    )
                return True
            except Exception as exc:
                if self._store.fail_job(
                    leased.job_id, type(exc).__name__, worker_id=self._worker_id
                ):
                    self._store.update_run_state(
                        leased.run_id, status="failed", phase="failed", closed=True
                    )
                raise
            except BaseException:
                self._store.release_job_lease(leased.job_id, worker_id=self._worker_id)
                raise
            finally:
                self._active_heartbeat = None

    def _apply_inbox_commands(self, run: Run) -> Run:
        commands = self._store.list_commands(run.id, unprocessed_only=True)
        if not commands:
            return run

        processed_ids: list[int] = []
        current = run
        for cmd in commands:
            processed_ids.append(cmd.id)
            if cmd.kind == "cancel":
                current = self._store.update_run_state(
                    current.id, status="cancelled", phase="cancelled", closed=True
                )
            elif cmd.kind == "pause":
                if current.status not in ("complete", "failed", "cancelled"):
                    current = self._store.update_run_state(current.id, status="paused")
            elif cmd.kind == "resume":
                if current.status == "paused":
                    next_phase = (
                        "awaiting_merge_approval"
                        if current.phase == "held_before_merge"
                        else current.phase
                    )
                    current = self._store.update_run_state(
                        current.id, status="running", phase=next_phase
                    )
            elif cmd.kind == "set_full_tilt":
                enabled = cmd.body_text.strip().lower() in ("true", "1", "on", "yes")
                current = self._store.update_run_state(current.id, full_tilt=enabled)
            elif cmd.kind == "shift_workflow":
                target_wf = cmd.body_text.strip()
                # `current`, not `run`: an earlier command in this batch may have shifted it.
                if REVIEW_WORKFLOW in (current.workflow, target_wf):
                    raise InvalidRequestError("shift_workflow does not apply to code-review")
                if target_wf not in VALID_WORKFLOWS:
                    raise InvalidRequestError(f"invalid workflow: {target_wf}")
                current = self._store.update_run_state(
                    current.id, workflow=cast(WorkflowId, target_wf)
                )
            elif cmd.kind == "checkpoint_decide" and (
                current.status == "awaiting_human" or current.phase == "held_before_merge"
            ):
                next_phase = (
                    "awaiting_merge_approval"
                    if current.phase == "held_before_merge"
                    else current.phase
                )
                current = self._store.update_run_state(
                    current.id, status="running", phase=next_phase
                )

        self._store.mark_commands_processed(processed_ids)
        return current

    def _task_inputs(self, run_id: int) -> tuple[str | None, list[str]]:
        """The ratified spec (if any) and the dispatch/message notes; one source for the coder
        brief and the cold `task.md`, so they never disagree about the current spec."""
        approved = [
            cp
            for cp in self._store.list_checkpoints(run_id, open_only=False)
            if cp.kind == "grill" and cp.status == "resolved" and cp.decision_text == "approve"
        ]
        spec_text: str | None = None
        if approved:
            latest = max(approved, key=lambda cp: cp.seq_no)
            artifact = (
                self._store.get_artifact_by_id(latest.artifact_version_id)
                if latest.artifact_version_id is not None
                else None
            )
            if artifact is None:
                raise BureauError("approved grill checkpoint has no spec artifact")
            spec_text = artifact.content_text
        commands: list[Command] = self._store.list_commands(run_id, unprocessed_only=False)
        notes = [
            c.body_text.strip()
            for c in commands
            if c.kind in ("dispatch", "message") and c.body_text.strip()
        ]
        return spec_text, notes

    def _latest_task_brief(self, run_id: int) -> str:
        return compose_task_brief(*self._task_inputs(run_id))

    def _cold_task_markdown(self, run: Run) -> str:
        return compose_cold_task_md(run.title, *self._task_inputs(run.id))

    def _latest_failure_feedback(self, run: Run) -> str:
        if run.head_sha is None:
            return ""
        gates = [
            g for g in self._store.list_gate_runs(run.id, head_sha=run.head_sha) if g.exit_code != 0
        ]
        if gates:
            return "\n".join(
                f"[{g.gate_name}] exit {g.exit_code}: {g.log_text[:500]}" for g in gates
            )
        verdicts = self._store.list_verdicts(run.id, git_head_sha=run.head_sha)
        if verdicts and verdicts[-1].findings:
            return "\n".join(
                f"- [{f.code}] ({f.severity}) {f.anchor_path}: {f.summary}"
                for f in verdicts[-1].findings
            )
        return ""

    def _drive_build_review_cold(
        self, run: Run, project: Project, *, heartbeat: _LeaseHeartbeat
    ) -> None:
        current = run
        if current.phase == "awaiting_merge_approval":
            self._handle_merge_decision(current, project, heartbeat=heartbeat)
            return

        prior_spawns = self._count_prior_coder_spawns(current.id)
        max_attempts = 1 + MAX_CODER_BOUNCES
        feedback_notes = (
            self._latest_failure_feedback(current)
            if current.phase == "coding" and prior_spawns > 0
            else ""
        )

        if current.phase == "awaiting_adjudication":
            should_continue, feedback_notes = self._handle_adjudication_decision(current, project)
            if not should_continue:
                return
            max_attempts = prior_spawns + 1 + MAX_CODER_BOUNCES
            current = self._store.update_run_state(current.id, status="running", phase="coding")

        if current.phase == "queued":
            heartbeat.assert_active()
            current = self._setup_delivery(current, project)

        skip_coder_once = (
            current.phase in ("local_gates", "cold_review")
            and current.head_sha is not None
            and current.head_sha != current.base_sha
        )

        while True:
            heartbeat.assert_active()
            if skip_coder_once:
                skip_coder_once = False
            else:
                bounce_no = self._count_prior_coder_spawns(current.id)
                current, dirty_error = self._run_coder_pass(
                    current, project, bounce_no=bounce_no, feedback_notes=feedback_notes
                )
                if dirty_error:
                    used = self._count_prior_coder_spawns(current.id)
                    if used >= max_attempts:
                        self._park_for_human_escalation(
                            current,
                            question=(
                                f"Coder left uncommitted files after {used} attempt(s)."
                                " Retry or cancel?"
                            ),
                        )
                        return
                    current = self._store.update_run_state(current.id, phase="coding")
                    feedback_notes = f"Fix uncommitted working-tree state:\n{dirty_error}"
                    continue

            heartbeat.assert_active()
            gates_ok, gate_summary = self._run_local_gates(current, project)
            if not gates_ok:
                used = self._count_prior_coder_spawns(current.id)
                if used >= max_attempts:
                    self._park_for_human_escalation(
                        current,
                        question=(
                            f"Local gates failed after {used} coder attempt(s) at HEAD"
                            f" {(current.head_sha or '')[:8]}. Inspect or cancel?"
                        ),
                    )
                    return
                current = self._store.update_run_state(current.id, phase="coding")
                feedback_notes = f"Fix failing local gate(s):\n{gate_summary}"
                continue

            heartbeat.assert_active()
            current = self._store.update_run_state(current.id, phase="cold_review")
            approved, review_summary = self._run_cold_review_pass(current, project)
            if not approved:
                used = self._count_prior_coder_spawns(current.id)
                if used >= max_attempts:
                    self._park_for_human_escalation(
                        current,
                        question=(
                            f"Cold Challenger blocked diff after {used} attempt(s)."
                            " Adjudicate findings?"
                        ),
                    )
                    return
                current = self._store.update_run_state(current.id, phase="coding")
                feedback_notes = f"Address Cold Challenger blocker(s):\n{review_summary}"
                continue

            heartbeat.assert_active()
            self._open_merge_checkpoint(current, project)
            return

    def _open_merge_checkpoint(self, run: Run, project: Project) -> None:
        assert_wt = Path(run.worktree_path or "")
        assert_branch = run.branch or ""
        self._git.push_branch(
            assert_wt, github_repo=project.github_repo, branch=assert_branch
        )
        diff_art = self._store.get_artifact(run.id, kind="diff", name="diff.patch")
        self._open_checkpoint(
            run,
            kind="external_action",
            artifact_version_id=diff_art.id if diff_art is not None else None,
            question=(
                f"Approve merge commit (--merge) for PR #{run.pr_number}"
                f" at HEAD {(run.head_sha or '')[:8]}?"
            ),
            options=(
                CheckpointOption(
                    ordinal=1,
                    option_key="approve",
                    label="Approve and merge commit (--merge)",
                ),
                CheckpointOption(
                    ordinal=2,
                    option_key="hold",
                    label="Hold PR open without merging",
                ),
            ),
            status="awaiting_human",
            phase="awaiting_merge_approval",
        )

    def _handle_adjudication_decision(
        self,
        run: Run,
        project: Project,
        *,
        park_phase: str = "awaiting_adjudication",
    ) -> tuple[bool, str]:
        checkpoints = self._store.list_checkpoints(run.id, open_only=False)
        fork_cps = [cp for cp in checkpoints if cp.kind == "genuine_fork"]
        if not fork_cps:
            raise InvalidRequestError("missing genuine_fork checkpoint for adjudication")

        latest_cp = fork_cps[-1]
        if latest_cp.status == "open":
            self._store.update_run_state(
                run.id, status="awaiting_human", phase=park_phase
            )
            return False, ""

        decision = (latest_cp.decision_text or "").strip().lower()
        if decision == "cancel":
            if run.worktree_path is not None:
                self._git.remove_worktree(
                    github_repo=project.github_repo,
                    worktree_path=Path(run.worktree_path),
                )
            self._store.update_run_state(
                run.id,
                status="cancelled",
                phase="cancelled",
                clear_worktree_path=True,
                closed=True,
            )
            return False, ""

        if decision == "retry":
            return True, self._latest_failure_feedback(run)

        raise InvalidRequestError(f"unsupported adjudication decision: {decision!r}")

    def _count_prior_coder_spawns(self, run_id: int) -> int:
        return sum(1 for s in self._store.list_spawns(run_id) if s.role == "mage")

    def _setup_delivery(self, run: Run, project: Project) -> Run:
        brief = self._latest_task_brief(run.id) or run.title
        issue_no = run.issue_number
        if issue_no is None:
            issue_no = self._delivery.ensure_issue(
                github_repo=project.github_repo,
                title=run.title,
                body=brief,
            )
        prepared = self._git.create_worktree(
            github_repo=project.github_repo,
            base_branch=project.default_base_branch,
            run_slug=run.slug,
            issue_number=issue_no,
        )
        self._git.push_branch(
            prepared.worktree_path,
            github_repo=project.github_repo,
            branch=prepared.branch,
        )
        pr_no = self._delivery.open_draft_pr(
            github_repo=project.github_repo,
            base_branch=project.default_base_branch,
            head_branch=prepared.branch,
            title=run.title,
            issue_number=issue_no,
        )
        return self._store.update_run_state(
            run.id,
            status="running",
            phase="coding",
            worktree_path=str(prepared.worktree_path),
            branch=prepared.branch,
            base_sha=prepared.base_sha,
            head_sha=prepared.head_sha,
            issue_number=issue_no,
            pr_number=pr_no,
        )

    def _run_coder_pass(
        self,
        run: Run,
        project: Project,
        *,
        bounce_no: int,
        feedback_notes: str,
        extra_context: str = "",
    ) -> tuple[Run, str]:
        if run.worktree_path is None or run.base_sha is None or run.branch is None:
            raise InvalidRequestError("run missing worktree_path or base_sha")

        worktree = Path(run.worktree_path)
        snapshot = self._store.get_routing_snapshot()
        route = resolve_role_model(
            snapshot,
            runtime=run.runtime,
            role="mage",
            bounce_no=bounce_no,
        )
        brief = self._latest_task_brief(run.id)
        prompt = f"Task: {run.title}\n\nBrief:\n{brief}\n"
        if feedback_notes:
            prompt += f"\nRework instructions:\n{feedback_notes}\n"
        if extra_context:
            prompt += f"\nContext:\n{extra_context}\n"

        completed = self._spawn_runner.execute(
            SpawnSpec(
                run_id=run.id,
                role="mage",
                host=run.runtime,
                configured_model=route.configured_model,
                actual_model=route.actual_model,
                attempt_no=bounce_no + 1,
                override_reason=route.override_reason,
                is_rework=bounce_no > 0,
                prompt=prompt,
                cwd=worktree,
                isolated=False,
                read_only=False,
                phase="coding",
            )
        )
        if completed.record.status != "complete":
            raise BureauError(f"coder spawn failed with status {completed.record.status}")

        if not self._git.is_worktree_clean(worktree):
            return (
                run,
                "uncommitted or untracked files remain in worktree; commit all changes cleanly",
            )

        diff_snap = self._git.capture_diff(worktree, base_sha=run.base_sha)
        if not diff_snap.diff_text.strip():
            raise BureauError("coder completed without committing any diff")

        self._store.save_artifact(
            run_id=run.id,
            kind="diff",
            name="diff.patch",
            content_text=diff_snap.diff_text,
            git_base_sha=diff_snap.base_sha,
            git_head_sha=diff_snap.head_sha,
            created_by_spawn_id=completed.record.id,
        )
        self._git.push_backup_ref(
            worktree, github_repo=project.github_repo, branch=run.branch
        )
        updated = self._store.update_run_state(
            run.id,
            status="running",
            phase="local_gates",
            head_sha=diff_snap.head_sha,
        )
        return updated, ""

    def _run_local_gates(self, run: Run, project: Project) -> tuple[bool, str]:
        if run.worktree_path is None or run.base_sha is None or run.head_sha is None:
            raise InvalidRequestError("run missing worktree_path or SHAs for local gates")
        worktree = Path(run.worktree_path)
        if not self._git.is_worktree_clean(worktree):
            raise InvalidRequestError("cannot execute local gates on a dirty worktree")

        diff_snap = self._git.capture_diff(worktree, base_sha=run.base_sha)
        surfaces = classify_risk_surfaces(diff_snap.changed_paths, diff_snap.diff_text)

        gates = project.gates or ()
        if not gates:
            res = self._sandbox.run_gate(worktree, "git diff --check")
            self._assert_lease_active()
            self._store.record_gate_run(
                run_id=run.id,
                mode="local",
                head_sha=diff_snap.head_sha,
                gate_name="git-diff-check",
                exit_code=res.exit_code,
                duration_ms=res.duration_ms,
                log_text=res.log_text,
                surfaces=surfaces,
            )
            return res.exit_code == 0, res.log_text

        failures: list[str] = []
        for gate in gates:
            res = self._sandbox.run_gate(worktree, gate.command)
            # A gate can outlast the lease: a stale worker's late green must not land at HEAD.
            self._assert_lease_active()
            self._store.record_gate_run(
                run_id=run.id,
                mode="local",
                head_sha=diff_snap.head_sha,
                gate_name=gate.name,
                exit_code=res.exit_code,
                duration_ms=res.duration_ms,
                log_text=res.log_text,
                surfaces=surfaces,
            )
            if res.exit_code != 0:
                failures.append(f"[{gate.name}] exit {res.exit_code}: {res.log_text[:500]}")

        return len(failures) == 0, "\n".join(failures)

    def _assert_lease_active(self) -> None:
        """`assert_active` on the step's heartbeat; a no-op outside `step_once` (a direct
        call with no lease). It reads the last renewal tick, so it narrows the stale-write
        window rather than closing it."""
        if self._active_heartbeat is not None:
            self._active_heartbeat.assert_active()

    def _run_cold_review_pass(self, run: Run, project: Project) -> tuple[bool, str]:
        _ = project
        if run.worktree_path is None or run.base_sha is None or run.head_sha is None:
            raise InvalidRequestError("run missing worktree_path or SHAs for cold review")

        worktree = Path(run.worktree_path)
        diff_snap = self._git.capture_diff(worktree, base_sha=run.base_sha)
        diff_art = self._store.get_artifact(run.id, kind="diff", name="diff.patch")

        snapshot = self._store.get_routing_snapshot()
        route = resolve_role_model(snapshot, runtime=run.runtime, role="cold_reviewer")
        prior_reviews = sum(
            1 for s in self._store.list_spawns(run.id) if s.role == "cold_reviewer"
        )

        with tempfile.TemporaryDirectory(dir=str(self._stage_root), prefix="bureau-src-") as src_d:
            src_dir = Path(src_d)
            diff_file = src_dir / "diff.patch"
            task_file = src_dir / "task.md"
            diff_file.write_text(diff_snap.diff_text, encoding="utf-8")
            task_file.write_text(self._cold_task_markdown(run), encoding="utf-8")
            outcome = run_cold_diff_review(
                run_id=run.id,
                inputs={"diff.patch": diff_file, "task.md": task_file},
                spawn_runner=self._spawn_runner,
                host=run.runtime,
                configured_model=route.configured_model,
                actual_model=route.actual_model,
                attempt_no=prior_reviews + 1,
                override_reason=route.override_reason,
                stage_root=self._stage_root,
                phase="cold_review",
            )

        verdict = self._store.record_verdict(
            run_id=run.id,
            spawn_id=outcome.spawn.record.id,
            review_mode="build_diff",
            decision=outcome.decision,
            findings=outcome.findings,
            artifact_version_id=diff_art.id if diff_art is not None else None,
            git_head_sha=diff_snap.head_sha,
            diff_sha=outcome.diff_sha,
        )
        if verdict.decision in ("APPROVED", "APPROVED_WITH_WARNINGS"):
            return True, ""

        summary = "\n".join(
            f"- [{f.code}] ({f.severity}) {f.anchor_path}: {f.summary}"
            for f in verdict.findings
        )
        return False, summary

    def _open_checkpoint(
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
    ) -> Checkpoint:
        """Open a checkpoint, park the run, then send the card. The card goes out only once the
        run reads `status` / `phase`, so a chat answer never races the state write."""
        cp = self._store.create_checkpoint(
            run_id=run.id,
            kind=kind,
            question=question,
            options=options,
            signals=signals,
            artifact_version_id=artifact_version_id,
        )
        updated = self._store.update_run_state(run.id, status=status, phase=phase)
        self._notifier.checkpoint_opened(updated, cp)
        return cp

    def _park_for_human_escalation(self, run: Run, *, question: str) -> None:
        self._open_checkpoint(
            run,
            kind="genuine_fork",
            question=question,
            options=(
                CheckpointOption(ordinal=1, option_key="retry", label="Retry coder pass"),
                CheckpointOption(ordinal=2, option_key="cancel", label="Cancel run"),
            ),
            signals=(1,),
            status="awaiting_human",
            phase="awaiting_adjudication",
        )

    def _handle_merge_decision(
        self,
        run: Run,
        project: Project,
        *,
        heartbeat: Heartbeat,
        terminal_check: Callable[[Run, Project], None] | None = None,
    ) -> None:
        if run.workflow == REVIEW_WORKFLOW:
            # Its `branch` / `pr_number` name the reviewed target, never a PR it may merge.
            raise InvalidRequestError("code-review runs never merge")
        checkpoints = self._store.list_checkpoints(run.id, open_only=False)
        merge_cps = [cp for cp in checkpoints if cp.kind == "external_action"]
        if not merge_cps:
            raise InvalidRequestError("missing external_action checkpoint for merge")

        latest_cp = merge_cps[-1]
        if latest_cp.status == "open":
            self._store.update_run_state(
                run.id, status="awaiting_human", phase="awaiting_merge_approval"
            )
            return

        decision = (latest_cp.decision_text or "").strip().lower()
        if decision != "approve":
            # Create a fresh open checkpoint so a later `resume` can still approve merge
            self._open_checkpoint(
                run,
                kind="external_action",
                artifact_version_id=latest_cp.artifact_version_id,
                question=latest_cp.question,
                options=latest_cp.options,
                status="paused",
                phase="held_before_merge",
            )
            return

        if run.head_sha is None or run.pr_number is None or run.branch is None:
            raise InvalidRequestError("run missing head_sha, pr_number, or branch for merge")

        # Verify checkpoint artifact binding matches run.head_sha
        if latest_cp.artifact_version_id is None:
            raise InvalidRequestError("external_action checkpoint has no bound diff artifact")
        bound_art = self._store.get_artifact_by_id(latest_cp.artifact_version_id)
        if bound_art is None or bound_art.git_head_sha != run.head_sha:
            raise InvalidRequestError(
                "approved checkpoint artifact SHA does not match current branch HEAD"
            )

        if run.worktree_path is not None and Path(run.worktree_path).exists():
            if self._git.has_tracked_modifications(Path(run.worktree_path)):
                raise InvalidRequestError("worktree has uncommitted tracked changes before merge")
            live_head = self._git.read_head_sha(Path(run.worktree_path))
            if live_head != run.head_sha:
                raise InvalidRequestError(
                    f"worktree HEAD {live_head} drifted from approved {run.head_sha}"
                )

        if terminal_check is None:
            required_gates = [g.name for g in project.gates]
            gate_runs = self._store.list_gate_runs(run.id, head_sha=run.head_sha)
            verdicts = self._store.list_verdicts(run.id, git_head_sha=run.head_sha)
            verify_terminal_pairing(
                head_sha=run.head_sha,
                required_gate_names=required_gates,
                gate_runs=gate_runs,
                verdicts=verdicts,
            )
        else:
            terminal_check(run, project)

        heartbeat.assert_active()
        self._delivery.merge_pr(
            github_repo=project.github_repo,
            pr_number=run.pr_number,
            head_sha=run.head_sha,
            merge_method="merge",
        )
        if run.worktree_path is not None:
            wt_path = Path(run.worktree_path)
            if wt_path.exists():
                self._git.delete_backup_ref(
                    wt_path, github_repo=project.github_repo, branch=run.branch
                )
            self._git.remove_worktree(github_repo=project.github_repo, worktree_path=wt_path)

        self._store.update_run_state(
            run.id,
            status="complete",
            phase="complete",
            clear_worktree_path=True,
            closed=True,
        )

    # `BuildHost` (`workflows/build_steps.py`): public delegates for the building drivers.

    def setup_delivery(self, run: Run, project: Project) -> Run:
        return self._setup_delivery(run, project)

    def run_coder_pass(
        self,
        run: Run,
        project: Project,
        *,
        bounce_no: int,
        feedback_notes: str,
        extra_context: str = "",
    ) -> tuple[Run, str]:
        return self._run_coder_pass(
            run,
            project,
            bounce_no=bounce_no,
            feedback_notes=feedback_notes,
            extra_context=extra_context,
        )

    def run_local_gates(self, run: Run, project: Project) -> tuple[bool, str]:
        return self._run_local_gates(run, project)

    def run_cold_review_pass(self, run: Run, project: Project) -> tuple[bool, str]:
        return self._run_cold_review_pass(run, project)

    def open_merge_checkpoint(self, run: Run, project: Project) -> None:
        self._open_merge_checkpoint(run, project)

    def handle_merge_decision(
        self,
        run: Run,
        project: Project,
        *,
        heartbeat: Heartbeat,
        terminal_check: Callable[[Run, Project], None] | None = None,
    ) -> None:
        self._handle_merge_decision(
            run, project, heartbeat=heartbeat, terminal_check=terminal_check
        )

    def handle_adjudication_decision(
        self,
        run: Run,
        project: Project,
        *,
        park_phase: str = "awaiting_adjudication",
    ) -> tuple[bool, str]:
        return self._handle_adjudication_decision(run, project, park_phase=park_phase)

    def park_for_human_escalation(self, run: Run, *, question: str) -> None:
        self._park_for_human_escalation(run, question=question)

    def open_checkpoint(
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
    ) -> Checkpoint:
        return self._open_checkpoint(
            run,
            kind=kind,
            question=question,
            options=options,
            signals=signals,
            artifact_version_id=artifact_version_id,
            status=status,
            phase=phase,
        )

    def count_prior_coder_spawns(self, run_id: int) -> int:
        return self._count_prior_coder_spawns(run_id)

    def cold_task_markdown(self, run: Run) -> str:
        return self._cold_task_markdown(run)

    def latest_task_brief(self, run_id: int) -> str:
        return self._latest_task_brief(run_id)

    def latest_failure_feedback(self, run: Run) -> str:
        return self._latest_failure_feedback(run)
