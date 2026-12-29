"""`BuildHost`: the `build-review-cold` steps the building drivers reuse (D-6).

`BureauLiteDriver` and `BugFixDriver` take a `BuildHost`; `StepWorker` satisfies it with public
methods that delegate to its private steps. `CodeReviewDriver` builds nothing and takes none.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Protocol

from bureau.models import (
    Checkpoint,
    CheckpointKind,
    CheckpointOption,
    Project,
    Run,
    RunStatus,
)
from bureau.worker.workflows.planning import Heartbeat


class BuildHost(Protocol):
    def setup_delivery(self, run: Run, project: Project) -> Run: ...

    def run_coder_pass(
        self,
        run: Run,
        project: Project,
        *,
        bounce_no: int,
        feedback_notes: str,
        extra_context: str = "",
    ) -> tuple[Run, str]: ...

    def run_local_gates(self, run: Run, project: Project) -> tuple[bool, str]: ...

    def run_cold_review_pass(self, run: Run, project: Project) -> tuple[bool, str]: ...

    def open_merge_checkpoint(self, run: Run, project: Project) -> None: ...

    def handle_merge_decision(
        self,
        run: Run,
        project: Project,
        *,
        heartbeat: Heartbeat,
        terminal_check: Callable[[Run, Project], None] | None = None,
    ) -> None: ...

    def handle_adjudication_decision(
        self,
        run: Run,
        project: Project,
        *,
        park_phase: str = "awaiting_adjudication",
    ) -> tuple[bool, str]: ...

    def park_for_human_escalation(self, run: Run, *, question: str) -> None: ...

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
    ) -> Checkpoint: ...

    def count_prior_coder_spawns(self, run_id: int) -> int: ...

    def cold_task_markdown(self, run: Run) -> str: ...

    def latest_task_brief(self, run_id: int) -> str: ...

    def latest_failure_feedback(self, run: Run) -> str: ...
