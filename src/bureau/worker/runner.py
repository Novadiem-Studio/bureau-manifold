"""Burst-and-park deterministic StepWorker driving `build-review-cold` (FR-2..FR-9, AC-3).

Lifecycle of `build-review-cold`:
1. `queued` -> `setup_delivery`: ensure issue, create isolated worktree + `[skip ci]` commit,
   push branch, open draft PR (`Closes #<issue>`).
2. `coding`: resolve coder model (escalating on bounce 1..2), invoke coder via
   `GuaranteedSpawnRunner`, snapshot diff into `artifact_versions`, push `refs/backup/<branch>`.
3. `local_gates`: execute committed `ProjectGate` commands at `head_sha`, classify `S1..S5`
   surfaces, record `gate_runs`. Bounce to `coding` (up to 2 times) or raise `genuine_fork` on
   failure.
4. `cold_review`: stage `/tmp/bureau-pkt-*` outside Git trees via `run_cold_diff_review` (locked
   `strong` reviewer floor), record `verdicts` + `findings`. Bounce on `BLOCKED` or push PR head,
   create `external_action` merge checkpoint (`approve` / `hold`), mark run `awaiting_human`,
   complete `worker_jobs` row, and exit with 0 open processes.
5. `awaiting_merge_approval`: on `checkpoint_decide` (`approve`), verify `verify_terminal_pairing`
   at `head_sha`, merge with `merge_method="merge"`, delete backup ref, remove worktree, and mark
   run `complete`.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from bureau.exceptions import BureauError, InvalidRequestError
from bureau.models import CheckpointOption, Command, Project, Run
from bureau.providers.base import GuaranteedSpawnRunner, RuntimeProvider, SpawnSpec
from bureau.repositories.protocols import Store
from bureau.rules.pairing import verify_terminal_pairing
from bureau.rules.risk_surfaces import classify_risk_surfaces
from bureau.rules.routing import resolve_role_model
from bureau.worker.git_ops import GitWorktreeManager
from bureau.worker.github_delivery import DeliveryTransport
from bureau.worker.stager import run_cold_diff_review

MAX_CODER_BOUNCES = 2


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
    ) -> None:
        self._worker_id = worker_id
        self._store = store
        self._spawn_runner = GuaranteedSpawnRunner(store, provider)
        self._git = git_manager
        self._delivery = delivery
        self._stage_root = stage_root or Path(tempfile.gettempdir())
        self._lease_seconds = lease_seconds

    def step_once(self) -> bool:
        """Claim and process at most one pending `worker_jobs` row; return True if work ran."""
        leased = self._store.claim_next_job(
            worker_id=self._worker_id, lease_seconds=self._lease_seconds
        )
        if leased is None:
            return False

        try:
            run = self._store.get_run_by_id(leased.run_id)
            if run is None:
                self._store.complete_job(leased.job_id)
                return True

            project = self._store.get_project_by_slug(run.project_slug)
            if project is None:
                raise InvalidRequestError(f"missing project {run.project_slug}")

            run = self._apply_inbox_commands(run)
            if run.status in ("paused", "cancelled", "complete", "failed"):
                self._store.complete_job(leased.job_id)
                return True

            if run.workflow != "build-review-cold":
                raise InvalidRequestError(
                    f"workflow {run.workflow} is scheduled for Milestone 3; use build-review-cold"
                )

            self._drive_build_review_cold(run, project, job_id=leased.job_id)
            self._store.complete_job(leased.job_id)
            return True
        except BureauError as exc:
            self._store.update_run_state(
                leased.run_id, status="failed", phase="failed", closed=True
            )
            self._store.fail_job(leased.job_id, str(exc))
            return True
        except Exception as exc:
            self._store.update_run_state(
                leased.run_id, status="failed", phase="failed", closed=True
            )
            self._store.fail_job(leased.job_id, type(exc).__name__)
            raise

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
                current = self._store.update_run_state(current.id, status="paused")
            elif cmd.kind == "set_full_tilt":
                enabled = cmd.body_text.strip().lower() in ("true", "1", "on", "yes")
                current = self._store.update_run_state(current.id, full_tilt=enabled)
            elif cmd.kind == "checkpoint_decide" and current.status == "awaiting_human":
                # Wake the parked run so the phase machine inspects the resolved checkpoint
                current = self._store.update_run_state(current.id, status="running")

        self._store.mark_commands_processed(processed_ids)
        return current

    def _latest_task_brief(self, run_id: int) -> str:
        commands: list[Command] = self._store.list_commands(run_id, unprocessed_only=False)
        notes = [
            c.body_text.strip()
            for c in commands
            if c.kind in ("dispatch", "message") and c.body_text.strip()
        ]
        return "\n\n".join(notes)

    def _drive_build_review_cold(self, run: Run, project: Project, *, job_id: int) -> None:
        current = run
        if current.phase == "awaiting_merge_approval":
            self._handle_merge_decision(current, project)
            return

        if current.phase == "queued":
            current = self._setup_delivery(current, project)

        bounce_no = self._count_prior_coder_spawns(current.id)
        feedback_notes = ""

        while True:
            self._store.renew_job_lease(
                job_id, worker_id=self._worker_id, lease_seconds=self._lease_seconds
            )
            current = self._run_coder_pass(
                current, project, bounce_no=bounce_no, feedback_notes=feedback_notes
            )
            gates_ok, gate_summary = self._run_local_gates(current, project)
            if not gates_ok:
                bounce_no += 1
                if bounce_no > MAX_CODER_BOUNCES:
                    self._park_for_human_escalation(
                        current,
                        question=(
                            f"Local gates failed after {bounce_no} coder attempt(s) at HEAD"
                            f" {(current.head_sha or '')[:8]}. Inspect or cancel?"
                        ),
                    )
                    return
                feedback_notes = f"Fix failing local gate(s):\n{gate_summary}"
                continue

            approved, review_summary = self._run_cold_review_pass(current, project)
            if not approved:
                bounce_no += 1
                if bounce_no > MAX_CODER_BOUNCES:
                    self._park_for_human_escalation(
                        current,
                        question=(
                            f"Cold Challenger blocked diff after {bounce_no} attempt(s)."
                            f" Adjudicate findings?"
                        ),
                    )
                    return
                feedback_notes = f"Address Cold Challenger blocker(s):\n{review_summary}"
                continue

            # Both local gates and cold review are green at current.head_sha!
            assert_wt = Path(current.worktree_path or "")
            assert_branch = current.branch or ""
            self._git.push_branch(
                assert_wt, github_repo=project.github_repo, branch=assert_branch
            )
            diff_art = self._store.get_artifact(current.id, kind="diff", name="diff.patch")
            self._store.create_checkpoint(
                run_id=current.id,
                kind="external_action",
                artifact_version_id=diff_art.id if diff_art is not None else None,
                question=(
                    f"Approve merge commit (--merge) for PR #{current.pr_number}"
                    f" at HEAD {(current.head_sha or '')[:8]}?"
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
            )
            self._store.update_run_state(
                current.id,
                status="awaiting_human",
                phase="awaiting_merge_approval",
            )
            return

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
    ) -> Run:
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
            )
        )
        if completed.record.status != "complete":
            raise BureauError(f"coder spawn failed with status {completed.record.status}")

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
        return self._store.update_run_state(
            run.id,
            status="running",
            phase="local_gates",
            head_sha=diff_snap.head_sha,
        )

    def _run_local_gates(self, run: Run, project: Project) -> tuple[bool, str]:
        if run.worktree_path is None or run.base_sha is None or run.head_sha is None:
            raise InvalidRequestError("run missing worktree_path or SHAs for local gates")
        worktree = Path(run.worktree_path)
        diff_snap = self._git.capture_diff(worktree, base_sha=run.base_sha)
        surfaces = classify_risk_surfaces(diff_snap.changed_paths, diff_snap.diff_text)

        gates = project.gates or ()
        if not gates:
            # Record a synthetic clean git-diff-check gate so terminal pairing has SHA evidence
            res = self._git.run_gate_command(worktree, "git diff --check")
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
            res = self._git.run_gate_command(worktree, gate.command)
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
            task_file.write_text(
                f"# {run.title}\n\n{self._latest_task_brief(run.id)}\n", encoding="utf-8"
            )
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

    def _park_for_human_escalation(self, run: Run, *, question: str) -> None:
        self._store.create_checkpoint(
            run_id=run.id,
            kind="genuine_fork",
            question=question,
            options=(
                CheckpointOption(ordinal=1, option_key="retry", label="Retry coder pass"),
                CheckpointOption(ordinal=2, option_key="cancel", label="Cancel run"),
            ),
            signals=(1,),
        )
        self._store.update_run_state(
            run.id, status="awaiting_human", phase="awaiting_adjudication"
        )

    def _handle_merge_decision(self, run: Run, project: Project) -> None:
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
            self._store.update_run_state(run.id, status="paused", phase="held_before_merge")
            return

        if run.head_sha is None or run.pr_number is None or run.branch is None:
            raise InvalidRequestError("run missing head_sha, pr_number, or branch for merge")

        # Re-verify worktree HEAD matches approved SHA before merging
        if run.worktree_path is not None and Path(run.worktree_path).exists():
            live_head = self._git.read_head_sha(Path(run.worktree_path))
            if live_head != run.head_sha:
                raise InvalidRequestError(
                    f"worktree HEAD {live_head} drifted from approved {run.head_sha}"
                )

        required_gates = [g.name for g in project.gates]
        gate_runs = self._store.list_gate_runs(run.id, head_sha=run.head_sha)
        verdicts = self._store.list_verdicts(run.id, git_head_sha=run.head_sha)
        verify_terminal_pairing(
            head_sha=run.head_sha,
            required_gate_names=required_gates,
            gate_runs=gate_runs,
            verdicts=verdicts,
        )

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
