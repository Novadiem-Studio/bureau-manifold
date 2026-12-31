"""`bureau-lite` driver: per-commit risk scan, unit cold review, phase-boundary coverage, merge
unlock (D-1..D-5, D-13).

`drive` runs one phase per run (D-1):

- `queued`: tag pre-check at the mirror's base-branch tip (a malformed block refuses the run
  before any issue, branch or PR), then `setup_delivery`.
- `coding`: the reused coder pass, which leaves the run in `local_gates`.
- `risk_scan` (`local_gates` is treated as `risk_scan`): read the tags at `base_sha` (the
  authoritative read, so the coder cannot weaken them) and scan every listed commit without a row,
  against every parent. A listed commit with no parent, or with a parent that is neither
  `base_sha` nor another listed commit, fails the run (`OUTSIDE_PARENT_REFUSAL`) here and again
  at the boundary and the merge check.
- `unit_review`: one cold review of `next_review_window`, when there is one. The window always
  runs to HEAD, so a pass reviews at most once; a gap left after an approval (an unresolvable
  range) is caught at the boundary, never retried in a loop.
- `phase_gates`: the reused local gates at HEAD.
- `phase_boundary`: `close_phase`. A coverage gap parks at its own `genuine_fork`
  (`awaiting_boundary_adjudication`); `retry` there resumes at `risk_scan` with no coder spawn.
  A passing boundary opens the host's merge checkpoint (`awaiting_merge_approval`).
- `awaiting_merge_approval`: the host's merge decision with `terminal_check`, which replaces the
  verdict at HEAD with the coverage re-check on fresh git state plus the gates at HEAD (D-13).

BLOCKED reviews, red gates and a dirty tree bounce to `coding` while the coder budget lasts, then
park at the bounce-exhaustion fork (`awaiting_adjudication`), whose `retry` resumes at `coding`.
Each step writes its phase as it starts, so a restarted job resumes there and every spawn is
stamped with it.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Final

from bureau.exceptions import BureauError, GatePairingError, InvalidRequestError
from bureau.models import CheckpointOption, CommitScan, Project, Run, VerdictRecord
from bureau.providers.base import GuaranteedSpawnRunner
from bureau.repositories.protocols import Store
from bureau.rules.coverage import (
    COVERAGE_REVIEW_MODE,
    CoverageReport,
    ReviewEvidence,
    assert_parents_inside_range,
    assert_phase_coverage,
    check_phase_coverage,
    covered_commits,
    next_review_window,
    verdict_range,
)
from bureau.rules.pairing import verify_gates_at_head
from bureau.rules.risk_surfaces import (
    MAX_RISK_TAGS_BYTES,
    RISK_TAGS_PATH,
    parse_risk_tags,
    scan_commit,
)
from bureau.rules.routing import resolve_role_model
from bureau.worker.git_ops import GitOperationError, GitWorktreeManager
from bureau.worker.stager import run_cold_diff_review
from bureau.worker.workflows.build_steps import BuildHost
from bureau.worker.workflows.planning import Heartbeat

# Same budget as `build-review-cold` (`runner.MAX_CODER_BOUNCES`; a test pins the two equal).
# Not imported from `runner`, which imports this module.
MAX_CODER_BOUNCES: Final = 2

PHASE_QUEUED: Final = "queued"
PHASE_CODING: Final = "coding"
PHASE_LOCAL_GATES: Final = "local_gates"
PHASE_RISK_SCAN: Final = "risk_scan"
PHASE_UNIT_REVIEW: Final = "unit_review"
PHASE_PHASE_GATES: Final = "phase_gates"
PHASE_BOUNDARY: Final = "phase_boundary"
PHASE_AWAITING_ADJUDICATION: Final = "awaiting_adjudication"
PHASE_AWAITING_BOUNDARY: Final = "awaiting_boundary_adjudication"
PHASE_AWAITING_MERGE: Final = "awaiting_merge_approval"

BUREAU_LITE_PHASES: Final = frozenset(
    {
        PHASE_QUEUED,
        PHASE_CODING,
        PHASE_LOCAL_GATES,
        PHASE_RISK_SCAN,
        PHASE_UNIT_REVIEW,
        PHASE_PHASE_GATES,
        PHASE_BOUNDARY,
        PHASE_AWAITING_ADJUDICATION,
        PHASE_AWAITING_BOUNDARY,
        PHASE_AWAITING_MERGE,
    }
)
_POST_CODER_PHASES: Final = frozenset(
    {PHASE_LOCAL_GATES, PHASE_RISK_SCAN, PHASE_UNIT_REVIEW, PHASE_PHASE_GATES, PHASE_BOUNDARY}
)

UNIT_PATCH_NAME: Final = "unit.patch"
UNKNOWN_PHASE: Final = "bureau-lite run is in a phase this workflow does not own"
WINDOW_HEAD_MOVED: Final = "worktree HEAD does not match the unit review window head"
BOUNDARY_HEAD_MOVED: Final = "worktree HEAD does not match the run head at the phase boundary"

_BOUNDARY_OPTIONS: Final = (
    CheckpointOption(ordinal=1, option_key="retry", label="Rescan and review again"),
    CheckpointOption(ordinal=2, option_key="cancel", label="Cancel run"),
)


class _Bounce(Exception):
    """A step failed in a way the coder can fix; carries the rework notes and the park text."""

    def __init__(
        self, feedback: str, question: str, *, attempts_label: str = "coder attempt(s)"
    ) -> None:
        super().__init__(question)
        self.feedback = feedback
        self.question = question
        # Only the park text differs: the dirty-tree park keeps BRC's "N attempt(s)" wording.
        self.attempts_label = attempts_label


class BureauLiteDriver:
    """Drives one `bureau-lite` run from its stored phase until it parks, closes or raises."""

    def __init__(
        self,
        store: Store,
        spawn_runner: GuaranteedSpawnRunner,
        git: GitWorktreeManager,
        stage_root: Path,
        host: BuildHost,
    ) -> None:
        # No store or git call here: `StepWorker` builds this on a partial store.
        self._store = store
        self._spawn_runner = spawn_runner
        self._git = git
        self._stage_root = stage_root
        self._host = host

    # --- driving ---------------------------------------------------------------------------------

    def drive(self, run: Run, project: Project, heartbeat: Heartbeat) -> None:
        phase = run.phase
        if phase not in BUREAU_LITE_PHASES:
            raise InvalidRequestError(UNKNOWN_PHASE)
        if phase == PHASE_AWAITING_MERGE:
            # The host's SHA binding and HEAD-drift guards run first, then `terminal_check`.
            self._host.handle_merge_decision(
                run, project, heartbeat=heartbeat, terminal_check=self.terminal_check
            )
            return

        current = run
        prior_spawns = self._host.count_prior_coder_spawns(current.id)
        max_attempts = 1 + MAX_CODER_BOUNCES
        feedback_notes = (
            self._host.latest_failure_feedback(current)
            if phase == PHASE_CODING and prior_spawns > 0
            else ""
        )

        if phase == PHASE_AWAITING_ADJUDICATION:
            # The handler writes state (a re-park, or a cancel that removes the worktree).
            heartbeat.assert_active()
            proceed, feedback_notes = self._host.handle_adjudication_decision(current, project)
            if not proceed:
                return
            max_attempts = prior_spawns + 1 + MAX_CODER_BOUNCES
            current = self._store.update_run_state(
                current.id, status="running", phase=PHASE_CODING
            )
        elif phase == PHASE_AWAITING_BOUNDARY:
            heartbeat.assert_active()
            proceed, _ = self._host.handle_adjudication_decision(
                current, project, park_phase=PHASE_AWAITING_BOUNDARY
            )
            if not proceed:
                return
            # A gap is a scan or review gap, not a code defect: rescan first, no coder spawn.
            max_attempts = prior_spawns + 1 + MAX_CODER_BOUNCES
            feedback_notes = ""
            current = self._store.update_run_state(
                current.id, status="running", phase=PHASE_RISK_SCAN
            )

        if current.phase == PHASE_QUEUED:
            self._precheck_base_tip_tags(project)
            heartbeat.assert_active()
            current = self._host.setup_delivery(current, project)

        while True:
            heartbeat.assert_active()
            try:
                if current.phase not in _POST_CODER_PHASES:
                    bounce_no = self._host.count_prior_coder_spawns(current.id)
                    current, dirty_error = self._host.run_coder_pass(
                        current, project, bounce_no=bounce_no, feedback_notes=feedback_notes
                    )
                    # A coder pass can outlast the lease: no bounce or scan write after it.
                    heartbeat.assert_active()
                    if dirty_error:
                        raise _Bounce(
                            f"Fix uncommitted working-tree state:\n{dirty_error}",
                            "Coder left uncommitted files",
                            attempts_label="attempt(s)",
                        )
                passed = self._after_coder(current, project, heartbeat)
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
                feedback_notes = bounce.feedback
                continue

            if not passed:
                return
            heartbeat.assert_active()
            # Binds the latest `diff.patch`, saved by the coder pass at this HEAD; no full
            # `base..HEAD` review runs (D-13).
            self._host.open_merge_checkpoint(current, project)
            return

    def _after_coder(self, run: Run, project: Project, heartbeat: Heartbeat) -> bool:
        """Scan, unit review, gates and boundary from any post-coder phase. True when the
        boundary passes, False when it parked at the boundary fork; `_Bounce` to rework."""
        current = run
        if current.phase in (PHASE_LOCAL_GATES, PHASE_RISK_SCAN, PHASE_UNIT_REVIEW):
            current = self._store.update_run_state(current.id, phase=PHASE_RISK_SCAN)
            self._risk_scan(current, heartbeat)
            heartbeat.assert_active()
            current = self._unit_review(current, heartbeat)

        if current.phase == PHASE_PHASE_GATES:
            heartbeat.assert_active()
            gates_ok, gate_summary = self._host.run_local_gates(current, project)
            # Gates can outlast the lease: no bounce or boundary write from a stale worker.
            heartbeat.assert_active()
            if not gates_ok:
                raise _Bounce(
                    f"Fix failing local gate(s):\n{gate_summary}",
                    f"Local gates failed at HEAD {(current.head_sha or '')[:8]}",
                )
            current = self._store.update_run_state(current.id, phase=PHASE_BOUNDARY)

        heartbeat.assert_active()
        return self.close_phase(current, project)

    def _precheck_base_tip_tags(self, project: Project) -> None:
        """Refuse a malformed tag block before `setup_delivery` creates an issue, branch or PR."""
        _tip, text = self._git.read_base_tip_file(
            github_repo=project.github_repo,
            base_branch=project.default_base_branch,
            path=RISK_TAGS_PATH,
            max_bytes=MAX_RISK_TAGS_BYTES,
        )
        if text is not None:
            parse_risk_tags(text)

    # --- scan and review -------------------------------------------------------------------------

    def _risk_scan(self, run: Run, heartbeat: Heartbeat) -> None:
        worktree, base_sha, head_sha = _bound(run)
        # The authoritative tag read (D-2): at `base_sha`, never at a commit the coder made.
        text = self._git.read_file_at(
            worktree, sha=base_sha, path=RISK_TAGS_PATH, max_bytes=MAX_RISK_TAGS_BYTES
        )
        tags = parse_risk_tags(text) if text is not None else ()
        listing = self._git.list_commit_parents(worktree, base_sha=base_sha, head_sha=head_sha)
        # Before any scan row: a commit with a parent outside the range fails the run.
        assert_parents_inside_range(listing, base_sha)
        scanned = {scan.commit_sha for scan in self._store.list_commit_scans(run.id)}
        for sha, _parents in listing:
            if sha in scanned:
                continue
            heartbeat.assert_active()
            # Against every parent: a merge's first-parent diff hides what its other side adds.
            risks = [
                scan_commit(sha, snap.changed_paths, snap.diff_text, tags)
                for snap in self._git.capture_commit_parent_diffs(worktree, sha)
            ]
            self._store.record_commit_scan(
                run_id=run.id,
                commit_sha=sha,
                surfaces=tuple(dict.fromkeys(code for r in risks for code in r.surfaces)),
                risk_tags=tuple(dict.fromkeys(tag for r in risks for tag in r.risk_tags)),
            )

    def _unit_review(self, run: Run, heartbeat: Heartbeat) -> Run:
        """Review the next window once, if any; return the run in `phase_gates`. A BLOCKED
        verdict raises `_Bounce` with its findings."""
        worktree, base_sha, head_sha = _bound(run)
        commits = self._git.list_commits(worktree, base_sha=base_sha, head_sha=head_sha)
        flagged = {
            scan.commit_sha for scan in self._store.list_commit_scans(run.id) if scan.flagged
        }
        covered = covered_commits(self._evidence(run.id, worktree))
        window = next_review_window(commits, flagged, covered, base_sha)
        if window is None:
            return self._store.update_run_state(run.id, phase=PHASE_PHASE_GATES)

        current = self._store.update_run_state(run.id, phase=PHASE_UNIT_REVIEW)
        window_base, window_head = window
        if self._git.read_head_sha(worktree) != window_head:
            raise BureauError(WINDOW_HEAD_MOVED)
        # The raw reader, never `capture_diff`: diff attributes the coder committed must not hide
        # the window's lines from the reviewer, and its lossy decode cannot raise.
        diff_snap = self._git.capture_range_diff(
            worktree, base_sha=window_base, head_sha=window_head
        )

        route = resolve_role_model(
            self._store.get_routing_snapshot(), runtime=current.runtime, role="cold_reviewer"
        )
        prior_reviews = sum(
            1 for s in self._store.list_spawns(current.id) if s.role == "cold_reviewer"
        )
        with tempfile.TemporaryDirectory(dir=str(self._stage_root), prefix="bureau-src-") as src_d:
            src_dir = Path(src_d)
            diff_file = src_dir / "diff.patch"
            task_file = src_dir / "task.md"
            diff_file.write_text(diff_snap.diff_text, encoding="utf-8")
            task_file.write_text(self._host.cold_task_markdown(current), encoding="utf-8")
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
                phase=PHASE_UNIT_REVIEW,
            )

        # The review can outlast the lease; in bureau-lite this verdict is coverage evidence, so a
        # stale worker must not record it (or move the phase) after another took the run.
        heartbeat.assert_active()
        unit_art = self._store.save_artifact(
            run_id=current.id,
            kind="diff",
            name=UNIT_PATCH_NAME,
            content_text=diff_snap.diff_text,
            git_base_sha=window_base,
            git_head_sha=window_head,
        )
        verdict = self._store.record_verdict(
            run_id=current.id,
            spawn_id=outcome.spawn.record.id,
            review_mode=COVERAGE_REVIEW_MODE,
            decision=outcome.decision,
            findings=outcome.findings,
            artifact_version_id=unit_art.id,
            git_head_sha=window_head,
            diff_sha=outcome.diff_sha,
        )
        if _as_evidence(verdict, frozenset()).passing:
            return self._store.update_run_state(current.id, phase=PHASE_PHASE_GATES)

        summary = "\n".join(
            f"- [{f.code}] ({f.severity}) {f.anchor_path}: {f.summary}" for f in verdict.findings
        )
        raise _Bounce(
            f"Address Cold Challenger blocker(s):\n{summary}",
            f"Cold Challenger blocked unit window {window_base[:8]}..{window_head[:8]}",
        )

    def _evidence(self, run_id: int, worktree: Path) -> list[ReviewEvidence]:
        """One entry per `build_diff` verdict bound to a `diff` artifact (D-4): it covers
        `rev-list artifact base..artifact head`, head included; unresolvable covers nothing."""
        evidence: list[ReviewEvidence] = []
        for verdict in self._store.list_verdicts(run_id):
            if verdict.review_mode != COVERAGE_REVIEW_MODE or verdict.artifact_version_id is None:
                continue
            art = self._store.get_artifact_by_id(verdict.artifact_version_id)
            if art is None or art.kind != "diff":
                continue
            covered: frozenset[str] = frozenset()
            if art.git_base_sha is not None and art.git_head_sha is not None:
                try:
                    listed = self._git.list_commits(
                        worktree, base_sha=art.git_base_sha, head_sha=art.git_head_sha
                    )
                except GitOperationError:
                    listed = ()
                covered = verdict_range(listed, head_sha=art.git_head_sha)
            evidence.append(_as_evidence(verdict, covered))
        return evidence

    # --- boundary --------------------------------------------------------------------------------

    def _coverage_inputs(
        self, run: Run
    ) -> tuple[tuple[str, ...], list[CommitScan], list[ReviewEvidence]]:
        """A fresh `list_commits(base, HEAD)`, the stored scans and the verdict evidence.

        Coverage is `base..HEAD` at check time (R-5, D-4). A worktree HEAD past the stored
        `head_sha` (a gate command that committed) would leave its commits outside the listed
        range, so a mismatch fails the run with fixed text, as `WINDOW_HEAD_MOVED` does; a fork
        would not help, since `retry` rescans against the same stale `head_sha`."""
        worktree, base_sha, head_sha = _bound(run)
        if self._git.read_head_sha(worktree) != head_sha:
            raise BureauError(BOUNDARY_HEAD_MOVED)
        listing = self._git.list_commit_parents(worktree, base_sha=base_sha, head_sha=head_sha)
        # A plain `BureauError`, so `close_phase` fails the run rather than parking at the fork.
        assert_parents_inside_range(listing, base_sha)
        commits = tuple(sha for sha, _parents in listing)
        return commits, self._store.list_commit_scans(run.id), self._evidence(run.id, worktree)

    def coverage_report(self, run: Run, project: Project) -> CoverageReport:
        """The phase's coverage gaps; writes nothing."""
        _ = project
        return check_phase_coverage(*self._coverage_inputs(run))

    def close_phase(self, run: Run, project: Project) -> bool:
        """True when every listed commit is scanned and every flagged one covered. On a gap,
        park at the boundary fork (`retry` / `cancel`) and return False; never a merge
        checkpoint. A worktree HEAD that is not the stored head raises `BOUNDARY_HEAD_MOVED`."""
        _ = project
        try:
            assert_phase_coverage(*self._coverage_inputs(run))
        except GatePairingError as gap:
            # The message is fixed text: counts and at most five 8-char SHAs.
            self._host.open_checkpoint(
                run,
                kind="genuine_fork",
                question=f"{gap}. Rescan and review again, or cancel?",
                options=_BOUNDARY_OPTIONS,
                signals=(1,),
                status="awaiting_human",
                phase=PHASE_AWAITING_BOUNDARY,
            )
            return False
        return True

    def terminal_check(self, run: Run, project: Project) -> None:
        """The merge decision's check for `bureau-lite` (D-13): the coverage assertion on fresh
        git state, then the gates at HEAD. No verdict at HEAD is read; a gap raises
        `GatePairingError` and opens no fork."""
        assert_phase_coverage(*self._coverage_inputs(run))
        _worktree, _base_sha, head_sha = _bound(run)
        verify_gates_at_head(
            head_sha=head_sha,
            required_gate_names=[g.name for g in project.gates],
            gate_runs=self._store.list_gate_runs(run.id, head_sha=head_sha),
        )


def _as_evidence(verdict: VerdictRecord, covered: frozenset[str]) -> ReviewEvidence:
    """The verdict as coverage evidence; `ReviewEvidence.passing` is the one pass rule."""
    return ReviewEvidence(
        verdict_id=verdict.id,
        review_mode=verdict.review_mode,
        decision=verdict.decision,
        open_blocker_codes=tuple(
            f.code for f in verdict.findings if f.severity == "blocker" and f.status == "raised"
        ),
        covered_commits=covered,
    )


def _bound(run: Run) -> tuple[Path, str, str]:
    """The worktree and `(base_sha, head_sha)` every scan, review and coverage check reads."""
    if run.worktree_path is None or run.base_sha is None or run.head_sha is None:
        raise InvalidRequestError("run missing worktree_path or SHAs for bureau-lite")
    return Path(run.worktree_path), run.base_sha, run.head_sha
