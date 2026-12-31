"""Pure phase-boundary coverage rules for `bureau-lite` (D-4, AC-4, AC-5).

The commit list always comes from git at check time (`rev-list --reverse base_sha..HEAD`); scan
rows and verdict evidence are matched to it by SHA, so a scan or a verdict range for a rewritten
commit counts for nothing. Only `build_diff` verdicts count, and for each commit the latest
covering verdict by id decides.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Protocol

from bureau.exceptions import BureauError, GatePairingError
from bureau.models import ReviewMode, VerdictDecision
from bureau.rules.pairing import PASSING_DECISIONS

COVERAGE_REVIEW_MODE: ReviewMode = "build_diff"
MAX_REPORTED_SHAS = 5
OUTSIDE_PARENT_REFUSAL = (
    "bureau-lite refuses a commit in base..HEAD whose parent is neither base_sha nor another"
    " commit in that range"
)


class ScannedCommit(Protocol):
    """What coverage needs from a stored scan; `CommitScan` and `CommitRisk` both satisfy it."""

    @property
    def commit_sha(self) -> str: ...

    @property
    def flagged(self) -> bool: ...


@dataclass(frozen=True)
class ReviewEvidence:
    verdict_id: int
    review_mode: ReviewMode
    decision: VerdictDecision
    open_blocker_codes: tuple[str, ...]
    covered_commits: frozenset[str]

    @property
    def passing(self) -> bool:
        return (
            self.review_mode == COVERAGE_REVIEW_MODE
            and self.decision in PASSING_DECISIONS
            and not self.open_blocker_codes
        )


@dataclass(frozen=True)
class CoverageReport:
    unscanned: tuple[str, ...]
    unreviewed: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.unscanned and not self.unreviewed


def verdict_range(range_commits: Sequence[str], *, head_sha: str) -> frozenset[str]:
    """The commits a verdict covers: its artifact range `(git_base_sha, git_head_sha]` as listed
    by `rev-list git_base_sha..git_head_sha`, head included. A listing that does not contain the
    head is unresolvable and covers nothing (D-4)."""
    if head_sha not in range_commits:
        return frozenset()
    return frozenset(range_commits)


def covered_commits(evidence: Sequence[ReviewEvidence]) -> frozenset[str]:
    """Commits whose latest covering `build_diff` verdict (highest id) is passing."""
    latest: dict[str, ReviewEvidence] = {}
    for item in evidence:
        if item.review_mode != COVERAGE_REVIEW_MODE:
            continue
        for sha in item.covered_commits:
            seen = latest.get(sha)
            if seen is None or item.verdict_id > seen.verdict_id:
                latest[sha] = item
    return frozenset(sha for sha, item in latest.items() if item.passing)


def check_phase_coverage(
    commits: Sequence[str],
    scans: Sequence[ScannedCommit],
    evidence: Sequence[ReviewEvidence],
) -> CoverageReport:
    """Unscanned and unreviewed commits among `commits` (git order kept). Scans for commits not
    in `commits` are ignored; a commit with any flagged scan counts as flagged."""
    listed = set(commits)
    flagged: set[str] = set()
    scanned: set[str] = set()
    for scan in scans:
        if scan.commit_sha not in listed:
            continue
        scanned.add(scan.commit_sha)
        if scan.flagged:
            flagged.add(scan.commit_sha)
    covered = covered_commits(evidence)
    return CoverageReport(
        unscanned=tuple(sha for sha in commits if sha not in scanned),
        unreviewed=tuple(sha for sha in commits if sha in flagged and sha not in covered),
    )


def _short_list(shas: Sequence[str], limit: int) -> str:
    """Up to `limit` 8-char SHAs; `none` for an empty list, `...` when the budget hid them all."""
    shown = ", ".join(sha[:8] for sha in shas[:limit])
    if shown:
        return shown
    return "..." if shas else "none"


def assert_phase_coverage(
    commits: Sequence[str],
    scans: Sequence[ScannedCommit],
    evidence: Sequence[ReviewEvidence],
) -> CoverageReport:
    """`check_phase_coverage`, raising `GatePairingError` on any gap. The message holds only
    counts and at most five 8-char SHAs in all (unscanned ones first), never caller text."""
    report = check_phase_coverage(commits, scans, evidence)
    if not report.ok:
        unscanned_shown = report.unscanned[:MAX_REPORTED_SHAS]
        unreviewed_limit = MAX_REPORTED_SHAS - len(unscanned_shown)
        raise GatePairingError(
            f"phase coverage incomplete: {len(report.unscanned)} unscanned commit(s)"
            f" [{_short_list(unscanned_shown, MAX_REPORTED_SHAS)}],"
            f" {len(report.unreviewed)} flagged commit(s) without a passing cold verdict"
            f" [{_short_list(report.unreviewed, unreviewed_limit)}]"
        )
    return report


def commits_with_outside_parents(
    listing: Sequence[tuple[str, Sequence[str]]], base_sha: str
) -> tuple[str, ...]:
    """Listed commits (git order kept) with no parent, or with a parent that is neither
    `base_sha` nor another listed commit.

    Coverage reads each commit's own diffs, so it is sound only when every listed commit's
    parents are inside the range or `base_sha`. A merge whose other parent is an older commit
    of base history (`commit-tree <old tree> -p <old> -p <base>`) lists alone in
    `base..HEAD`, its first-parent diff is empty, and its tree can re-add code base removed.
    A root commit has no parent to diff against at all."""
    inside = {sha for sha, _parents in listing}
    inside.add(base_sha)
    return tuple(
        sha
        for sha, parents in listing
        if not parents or any(parent not in inside for parent in parents)
    )


def assert_parents_inside_range(
    listing: Sequence[tuple[str, Sequence[str]]], base_sha: str
) -> None:
    """`commits_with_outside_parents`, raising a plain `BureauError` with fixed text on any hit.
    Not `GatePairingError`: this fails the run; it is never a boundary gap a retry could fix."""
    if commits_with_outside_parents(listing, base_sha):
        raise BureauError(OUTSIDE_PARENT_REFUSAL)


def next_review_window(
    commits: Sequence[str],
    flagged: Collection[str],
    covered: Collection[str],
    base_sha: str,
) -> tuple[str, str] | None:
    """`(window_base, HEAD)` for the first uncovered flagged commit in git order, where
    `window_base` is the commit just before it (`base_sha` when it is the first listed commit);
    `None` when every flagged commit is covered or nothing is listed."""
    for index, sha in enumerate(commits):
        if sha in flagged and sha not in covered:
            window_base = commits[index - 1] if index > 0 else base_sha
            return window_base, commits[-1]
    return None
