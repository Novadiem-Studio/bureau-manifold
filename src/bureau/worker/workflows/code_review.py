"""`code-review` driver: a read-only cold audit of a target branch or PR (D-8, D-9).

`queued` -> `code_review` -> `complete`. The target's diff is taken from its merge base with the
project's base branch inside the bare mirror (`capture_target_diff`), saved as `review.patch`,
reviewed once by the cold Challenger and recorded as a `code_review` verdict. APPROVED and
BLOCKED both close the run: BLOCKED is a result here, not a bounce. No issue, branch, PR,
worktree or checkpoint, and no delivery call. `runs.branch` / `runs.pr_number` name the reviewed
target from creation; the worker's merge and `shift_workflow` guards keep any build path from
treating them as the run's own.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Final

from bureau.exceptions import InvalidRequestError
from bureau.models import REVIEW_WORKFLOW as REVIEW_WORKFLOW
from bureau.models import Project, Run
from bureau.providers.base import GuaranteedSpawnRunner
from bureau.repositories.protocols import Store
from bureau.rules.interview import compose_cold_task_md
from bureau.rules.routing import resolve_role_model
from bureau.worker.git_ops import DiffSnapshot, GitWorktreeManager
from bureau.worker.stager import run_cold_diff_review
from bureau.worker.workflows.planning import Heartbeat, TaskInputs

PHASE_QUEUED: Final = "queued"
PHASE_CODE_REVIEW: Final = "code_review"
REVIEW_PATCH_NAME: Final = "review.patch"
REVIEW_MODE: Final = "code_review"
REVIEW_LINE: Final = "Review the diff for correctness, security and missing tests; report findings."

UNKNOWN_PHASE: Final = "code-review run is in a phase this workflow does not own"
MISSING_TARGET: Final = "code-review run has no target branch or PR"
EMPTY_DIFF: Final = "code-review target has no changes against its merge base"


def target_line(run: Run, snap: DiffSnapshot) -> str:
    """The `task.md` line naming what was reviewed, with merge base and tip as 8-char SHAs."""
    target = f"PR #{run.pr_number}" if run.pr_number is not None else f"branch {run.branch}"
    return f"Target: {target} (merge base {snap.base_sha[:8]}, tip {snap.head_sha[:8]})"


class CodeReviewDriver:
    """Drives one `code-review` run from `queued` to `complete` in a single step."""

    def __init__(
        self,
        store: Store,
        spawn_runner: GuaranteedSpawnRunner,
        git: GitWorktreeManager,
        stage_root: Path,
        task_inputs: TaskInputs,
    ) -> None:
        # No store or git call here: `StepWorker` construction stays side-effect free.
        self._store = store
        self._spawn_runner = spawn_runner
        self._git = git
        self._stage_root = stage_root
        self._task_inputs = task_inputs

    def drive(self, run: Run, project: Project, heartbeat: Heartbeat) -> None:
        if run.phase not in (PHASE_QUEUED, PHASE_CODE_REVIEW):
            raise InvalidRequestError(UNKNOWN_PHASE)
        if run.branch is None and run.pr_number is None:
            # An interview-started `code-review` run never got a target.
            raise InvalidRequestError(MISSING_TARGET)
        heartbeat.assert_active()
        current = self._store.update_run_state(
            run.id, status="running", phase=PHASE_CODE_REVIEW
        )
        if any(v.review_mode == REVIEW_MODE for v in self._store.list_verdicts(current.id)):
            # A restarted job whose review already landed: close, never review twice.
            self._close(current)
            return

        snap = self._git.capture_target_diff(
            github_repo=project.github_repo,
            base_branch=project.default_base_branch,
            target_branch=current.branch,
            target_pr_number=current.pr_number,
        )
        # A fetch can outlast the lease: check again before anything is saved.
        heartbeat.assert_active()
        if not snap.diff_text.strip():
            raise InvalidRequestError(EMPTY_DIFF)
        artifact = self._store.save_artifact(
            run_id=current.id,
            kind="diff",
            name=REVIEW_PATCH_NAME,
            content_text=snap.diff_text,
            git_base_sha=snap.base_sha,
            git_head_sha=snap.head_sha,
        )
        current = self._store.update_run_state(
            current.id, base_sha=snap.base_sha, head_sha=snap.head_sha
        )

        route = resolve_role_model(
            self._store.get_routing_snapshot(), runtime=current.runtime, role="cold_reviewer"
        )
        prior_reviews = sum(
            1 for s in self._store.list_spawns(current.id) if s.role == "cold_reviewer"
        )
        heartbeat.assert_active()
        with tempfile.TemporaryDirectory(dir=str(self._stage_root), prefix="bureau-src-") as src_d:
            src_dir = Path(src_d)
            diff_file = src_dir / "diff.patch"
            task_file = src_dir / "task.md"
            diff_file.write_text(snap.diff_text, encoding="utf-8")
            task_file.write_text(self._task_markdown(current, snap), encoding="utf-8")
            outcome = run_cold_diff_review(
                run_id=current.id,
                inputs={"diff.patch": diff_file, "task.md": task_file},
                spawn_runner=self._spawn_runner,
                host=current.runtime,
                configured_model=route.configured_model,
                actual_model=route.actual_model,
                attempt_no=prior_reviews + 1,
                override_reason=route.override_reason,
                stage_root=self._stage_root,
                phase=PHASE_CODE_REVIEW,
            )

        # A worker that lost its lease during the review must not record it or close the run.
        heartbeat.assert_active()
        self._store.record_verdict(
            run_id=current.id,
            spawn_id=outcome.spawn.record.id,
            review_mode=REVIEW_MODE,
            decision=outcome.decision,
            findings=outcome.findings,
            artifact_version_id=artifact.id,
            git_head_sha=snap.head_sha,
            diff_sha=outcome.diff_sha,
        )
        self._close(current)

    def _task_markdown(self, run: Run, snap: DiffSnapshot) -> str:
        head = compose_cold_task_md(run.title, *self._task_inputs(run.id))
        return f"{head}\n{target_line(run, snap)}\n\n{REVIEW_LINE}\n"

    def _close(self, run: Run) -> None:
        self._store.update_run_state(run.id, status="complete", phase="complete", closed=True)
