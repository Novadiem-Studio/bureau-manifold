"""Pure tests for phase-boundary coverage and the review window (run-local AC-4, AC-5)."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from bureau.exceptions import BureauError, GatePairingError
from bureau.models import ReviewMode, VerdictDecision
from bureau.rules.coverage import (
    MAX_REPORTED_SHAS,
    OUTSIDE_PARENT_REFUSAL,
    CoverageReport,
    ReviewEvidence,
    ScannedCommit,
    assert_parents_inside_range,
    assert_phase_coverage,
    check_phase_coverage,
    commits_with_outside_parents,
    covered_commits,
    next_review_window,
    verdict_range,
)
from bureau.rules.risk_surfaces import CommitRisk, RiskTag, scan_commit

BASE = "0" * 40
C1, C2, C3, C4, C5, C6, C7 = (f"{n}" * 40 for n in "1234567")
COMMITS = (C1, C2, C3, C4)


@dataclass(frozen=True)
class _Scan:
    commit_sha: str
    flagged: bool


def _scans(*flagged: str, unflagged: tuple[str, ...] = ()) -> list[ScannedCommit]:
    scans: list[ScannedCommit] = [_Scan(sha, True) for sha in flagged]
    scans.extend(_Scan(sha, False) for sha in unflagged)
    return scans


def _evidence(
    verdict_id: int,
    covers: tuple[str, ...],
    *,
    decision: VerdictDecision = "APPROVED",
    blockers: tuple[str, ...] = (),
    review_mode: ReviewMode = "build_diff",
) -> ReviewEvidence:
    return ReviewEvidence(
        verdict_id=verdict_id,
        review_mode=review_mode,
        decision=decision,
        open_blocker_codes=blockers,
        covered_commits=frozenset(covers),
    )


def test_fully_covered_phase_is_ok() -> None:
    report = check_phase_coverage(
        COMMITS, _scans(C2, unflagged=(C1, C3, C4)), [_evidence(1, (C1, C2))]
    )
    assert report == CoverageReport(unscanned=(), unreviewed=())
    assert report.ok


def test_unflagged_phase_needs_no_verdict() -> None:
    assert check_phase_coverage(COMMITS, _scans(unflagged=COMMITS), []).ok


def test_unscanned_commit_reported() -> None:
    report = check_phase_coverage(COMMITS, _scans(unflagged=(C1, C3)), [])
    assert report.unscanned == (C2, C4)
    assert report.unreviewed == ()
    assert not report.ok


def test_flagged_commit_without_verdict_is_unreviewed() -> None:
    report = check_phase_coverage(COMMITS, _scans(C3, unflagged=(C1, C2, C4)), [])
    assert report.unreviewed == (C3,)
    assert not report.ok


@pytest.mark.parametrize(
    ("decision", "blockers"),
    [
        ("BLOCKED", ()),
        ("BLOCKED", ("C-1",)),
        ("APPROVED", ("C-1",)),
        ("APPROVED_WITH_WARNINGS", ("C-1",)),
    ],
)
def test_blocked_verdict_does_not_cover(
    decision: VerdictDecision, blockers: tuple[str, ...]
) -> None:
    evidence = [_evidence(1, (C1, C2), decision=decision, blockers=blockers)]
    report = check_phase_coverage(COMMITS, _scans(C2, unflagged=(C1, C3, C4)), evidence)
    assert report.unreviewed == (C2,)
    assert not report.ok
    assert covered_commits(evidence) == frozenset()


@pytest.mark.parametrize("decision", ["APPROVED", "APPROVED_WITH_WARNINGS"])
def test_passing_decisions_cover(decision: VerdictDecision) -> None:
    assert covered_commits([_evidence(1, (C1, C2), decision=decision)]) == {C1, C2}


@pytest.mark.parametrize("decision", ["PROCEED", "REVISE", "ESCALATE"])
def test_non_build_decisions_do_not_cover(decision: VerdictDecision) -> None:
    assert covered_commits([_evidence(1, (C1,), decision=decision)]) == frozenset()


@pytest.mark.parametrize("mode", ["code_review", "spec_plan", "prompts", "cold_checkpoint"])
def test_only_build_diff_verdicts_count(mode: ReviewMode) -> None:
    assert covered_commits([_evidence(1, (C1,), review_mode=mode)]) == frozenset()


def test_non_build_diff_verdict_does_not_shadow_a_build_diff_one() -> None:
    evidence = [
        _evidence(1, (C1,)),
        _evidence(2, (C1,), decision="BLOCKED", review_mode="code_review"),
    ]
    assert covered_commits(evidence) == {C1}


def test_latest_verdict_wins_blocked_after_approved() -> None:
    evidence = [_evidence(1, (C1, C2)), _evidence(2, (C1, C2), decision="BLOCKED")]
    assert covered_commits(evidence) == frozenset()
    # Order of the sequence does not matter; the verdict id does.
    assert covered_commits(list(reversed(evidence))) == frozenset()


def test_latest_verdict_wins_approved_after_blocked() -> None:
    evidence = [_evidence(2, (C1, C2)), _evidence(1, (C1, C2), decision="BLOCKED")]
    assert covered_commits(evidence) == {C1, C2}


def test_flagged_commit_fixed_later_is_covered_by_a_wider_passing_range() -> None:
    # C2 flagged, window (C1, C2] BLOCKED; fix commit C3; re-review (C1, C3] APPROVED.
    evidence = [_evidence(1, (C2,), decision="BLOCKED"), _evidence(2, (C2, C3))]
    report = check_phase_coverage(COMMITS, _scans(C2, unflagged=(C1, C3, C4)), evidence)
    assert report.ok


def test_flagged_commit_after_last_passing_range_is_unreviewed() -> None:
    evidence = [_evidence(1, (C1, C2))]
    report = check_phase_coverage(COMMITS, _scans(C2, C4, unflagged=(C1, C3)), evidence)
    assert report.unreviewed == (C4,)


def test_scans_for_commits_not_listed_are_ignored() -> None:
    # C6 was rewritten away; its stale flagged scan neither blocks nor counts as a scan.
    report = check_phase_coverage((C1, C2), _scans(C6, unflagged=(C1, C2)), [])
    assert report.ok
    report = check_phase_coverage((C1, C2), _scans(C6, unflagged=(C1,)), [])
    assert report.unscanned == (C2,)


@pytest.mark.parametrize("order", [(False, True), (True, False)])
def test_any_flagged_scan_flags_the_commit(order: tuple[bool, bool]) -> None:
    scans: list[ScannedCommit] = [_Scan(C1, flag) for flag in order]
    assert check_phase_coverage((C1,), scans, []).unreviewed == (C1,)


def test_commit_risk_satisfies_the_scan_protocol() -> None:
    tags = (RiskTag("atlas-reports", ("src/atlas/reports/**",)),)
    risks: list[CommitRisk] = [
        scan_commit(C1, ["README.md"], "", tags),
        scan_commit(C2, ["src/atlas/reports/summary.py"], "", tags),
    ]
    assert check_phase_coverage((C1, C2), risks, []).unreviewed == (C2,)


def test_range_includes_head_commit() -> None:
    # Window (C1, C3]: rev-list lists C2 and C3; C3, the window head, is the flagged commit.
    covers = verdict_range((C2, C3), head_sha=C3)
    assert C3 in covers
    report = check_phase_coverage(
        COMMITS, _scans(C3, unflagged=(C1, C2, C4)), [_evidence(1, tuple(covers))]
    )
    assert report.ok


def test_unresolvable_range_covers_nothing() -> None:
    assert verdict_range((), head_sha=C3) == frozenset()
    assert verdict_range((C1, C2), head_sha=C3) == frozenset()
    assert verdict_range((C1, C2), head_sha=C2) == {C1, C2}


def test_assert_phase_coverage_passes_and_returns_report() -> None:
    report = assert_phase_coverage(COMMITS, _scans(unflagged=COMMITS), [])
    assert report.ok


def test_assert_phase_coverage_message_is_fixed_and_bounded() -> None:
    commits = (C1, C2, C3, C4, C5, C6, C7)
    with pytest.raises(GatePairingError) as caught:
        assert_phase_coverage(commits, _scans(C1), [])
    message = str(caught.value)
    # Five SHAs in all: the unscanned list uses the whole budget.
    assert message == (
        "phase coverage incomplete: 6 unscanned commit(s)"
        " [22222222, 33333333, 44444444, 55555555, 66666666], 1 flagged commit(s)"
        " without a passing cold verdict [...]"
    )
    assert MAX_REPORTED_SHAS == 5
    assert C7[:8] not in message


def test_assert_phase_coverage_message_shares_the_sha_budget() -> None:
    commits = (C1, C2, C3, C4, C5, C6, C7)
    scans = _scans(C3, C4, C5, C6, C7)
    with pytest.raises(GatePairingError) as caught:
        assert_phase_coverage(commits, scans, [])
    assert str(caught.value) == (
        "phase coverage incomplete: 2 unscanned commit(s) [11111111, 22222222],"
        " 5 flagged commit(s) without a passing cold verdict [33333333, 44444444, 55555555]"
    )


def test_assert_phase_coverage_message_with_no_unscanned() -> None:
    with pytest.raises(GatePairingError) as caught:
        assert_phase_coverage((C1,), _scans(C1), [])
    assert str(caught.value) == (
        "phase coverage incomplete: 0 unscanned commit(s) [none], 1 flagged commit(s)"
        " without a passing cold verdict [11111111]"
    )


def test_window_none_when_all_flagged_covered() -> None:
    assert next_review_window(COMMITS, {C2}, {C1, C2}, BASE) is None
    assert next_review_window(COMMITS, set(), set(), BASE) is None


def test_window_none_for_empty_commit_list() -> None:
    assert next_review_window((), {C1}, set(), BASE) is None


def test_window_starts_before_first_uncovered_flagged_commit() -> None:
    assert next_review_window(COMMITS, {C3, C4}, set(), BASE) == (C2, C4)


def test_window_base_is_run_base_when_first_commit_is_flagged() -> None:
    assert next_review_window(COMMITS, {C1}, set(), BASE) == (BASE, C4)


def test_window_skips_covered_flagged_commits() -> None:
    assert next_review_window(COMMITS, {C1, C3}, {C1}, BASE) == (C2, C4)


def test_window_ignores_flagged_commits_not_listed() -> None:
    assert next_review_window(COMMITS, {C6}, set(), BASE) is None


def test_blocked_window_then_fix_commits_keeps_base_and_moves_head() -> None:
    commits: tuple[str, ...] = (C1, C2, C3)
    flagged = {C2}
    first = next_review_window(commits, flagged, set(), BASE)
    assert first == (C1, C3)
    blocked = [_evidence(1, (C2, C3), decision="BLOCKED")]
    # The coder adds fix commits C4 and C5; the BLOCKED window covers nothing.
    commits = (C1, C2, C3, C4, C5)
    again = next_review_window(commits, flagged, covered_commits(blocked), BASE)
    assert again == (C1, C5)


# --- parents inside the range --------------------------------------------------------------------

OLD = "a" * 40  # an older commit of base history: never listed in base..HEAD


def test_linear_history_and_merges_of_listed_commits_have_no_outside_parent() -> None:
    listing = ((C1, (BASE,)), (C2, (C1,)), (C3, (BASE,)), (C4, (C2, C3)), (C5, (C4, BASE)))
    assert commits_with_outside_parents(listing, BASE) == ()
    assert_parents_inside_range(listing, BASE)
    assert commits_with_outside_parents((), BASE) == ()


@pytest.mark.parametrize(
    ("listing", "outside"),
    [
        # The Envoy's case: a merge of an old base commit and base lists alone.
        (((C1, (OLD, BASE)),), (C1,)),
        (((C1, (BASE, OLD)),), (C1,)),
        (((C1, (BASE,)), (C2, (OLD,))), (C2,)),
        (((C1, ()),), (C1,)),  # a root commit has no parent to diff against
        (((C1, (BASE,)), (C2, (C1, OLD)), (C3, (C2,)), (C4, ())), (C2, C4)),
    ],
)
def test_outside_parents_are_listed_in_git_order(
    listing: tuple[tuple[str, tuple[str, ...]], ...], outside: tuple[str, ...]
) -> None:
    assert commits_with_outside_parents(listing, BASE) == outside
    with pytest.raises(BureauError) as caught:
        assert_parents_inside_range(listing, BASE)
    # Fixed text, and not `GatePairingError`, which `close_phase` would park at its fork.
    assert str(caught.value) == OUTSIDE_PARENT_REFUSAL
    assert not isinstance(caught.value, GatePairingError)
