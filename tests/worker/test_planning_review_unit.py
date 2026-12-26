"""Planning driver, review half, through `StepWorker.step_once` (run-local AC-4, AC-8, AC-10,
AC-11, AC-14, AC-17, AC-18).

Stub store and scripted provider from the producer-half tests, no database and no real CLI. The
review store adds `overrule_findings`, an ordered event log (overrule, spawn, checkpoint) and a
forced decision that skips option validation; a recording delivery transport proves planning
never calls it.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal, cast

import pytest

from bureau.exceptions import InvalidRequestError
from bureau.models import (
    ArtifactKind,
    ArtifactVersion,
    Checkpoint,
    CheckpointKind,
    CheckpointOption,
    FindingInput,
    FindingRecord,
    FindingSeverity,
    TokenUsage,
    VerdictDecision,
    VerdictRecord,
)
from bureau.providers.base import ProviderResult, SpawnSpec
from bureau.repositories.protocols import Store
from bureau.rules import planning
from bureau.rules.ast_preflight import check_prompts, check_spec_plan, format_report
from bureau.worker import runner
from bureau.worker.github_delivery import DeliveryTransport
from bureau.worker.runner import LeaseLostError, StepWorker
from tests.worker.test_planning_producer_unit import (
    MALFORMED,
    PLAN_OK,
    PLAN_UNMAPPED,
    PROMPTS_OK,
    SECRET,
    SPEC_OK,
    UNMAPPED_REPORT,
    _approving_reviewer,
    _architect,
    _Harness,
    _keys,
    _StubStore,
    _to_design_model,
)

PROMPTS_MERGE = "# Prompts\n\n## 01 rows\n\nBuild the row writer for AC-1, then merge the PR.\n"
MERGE_REPORT = format_report(check_prompts(SPEC_OK, PLAN_OK, PROMPTS_MERGE))
SPELL_OK = json.dumps({"prompts_md": PROMPTS_OK})
SPELL_MERGE = json.dumps({"prompts_md": PROMPTS_MERGE})
ARCH_BAD = _architect(plan=PLAN_UNMAPPED)


def _finding(code: str, severity: FindingSeverity = "blocker") -> dict[str, str]:
    return {
        "code": code,
        "severity": severity,
        "root_domain": "requirements",
        "anchor_path": "spec.md",
        "anchor_quote": "Atlas writes",
        "summary": f"{code} needs work",
    }


def _reviewer(
    decision: VerdictDecision,
    *findings: tuple[str, FindingSeverity],
    diff_sha: str | None = None,
) -> Callable[[SpawnSpec], str]:
    """A cold verdict with `findings`, manifest computed from the staged packet."""

    def reply(spec: SpawnSpec) -> str:
        files = {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in spec.cwd.iterdir()
            if p.name != "artifacts.sha256"
        }
        primary = "prompts.md" if spec.phase == "prompts_review" else "spec.md"
        return json.dumps(
            {
                "decision": decision,
                "diff_sha": diff_sha or files[primary],
                "artifacts_read": files,
                "findings": [_finding(c, s) for c, s in findings],
            }
        )

    return reply


def _blocking(*codes: str, diff_sha: str | None = None) -> Callable[[SpawnSpec], str]:
    """A BLOCKED cold verdict naming `codes`, every one a blocker."""
    return _reviewer("BLOCKED", *((c, "blocker") for c in codes), diff_sha=diff_sha)


def _routes(*routes: tuple[str, str, str | None, Sequence[int]]) -> str:
    return json.dumps(
        {
            "routes": [
                {"code": code, "route": route, "overrule_reason": reason, "signals": list(sig)}
                for code, route, reason, sig in routes
            ]
        }
    )


def _fix(*codes: str) -> str:
    return _routes(*((c, "fix", None, ()) for c in codes))


class _ReviewStore(_StubStore):
    """The producer-half stub plus `overrule_findings`, an event log and a forced decision."""

    events: list[tuple[str, str]]

    def overrule_findings(self, verdict_id: int, reasons: Mapping[str, str]) -> list[FindingRecord]:
        if any(not r.strip() for r in reasons.values()):
            raise InvalidRequestError("overrule reason must be non-empty")
        (idx,) = [i for i, v in enumerate(self.verdicts) if v.id == verdict_id]
        verdict = self.verdicts[idx]
        if any(code not in {f.code for f in verdict.findings} for code in reasons):
            raise InvalidRequestError("unknown finding code for this verdict")
        findings = tuple(
            replace(f, status="overruled", overrule_reason=reasons[f.code])
            if f.code in reasons and f.status == "raised"
            else f
            for f in verdict.findings
        )
        self.verdicts[idx] = replace(verdict, findings=findings)
        self.events.append(("overrule", ",".join(sorted(reasons))))
        return [f for f in findings if f.code in reasons]

    def start_spawn(self, **kw: Any) -> Any:
        self.events.append(("spawn", kw["role"]))
        return super().start_spawn(**kw)

    def create_checkpoint(self, **kw: Any) -> Checkpoint:
        self.events.append(("checkpoint", kw["kind"]))
        return super().create_checkpoint(**kw)

    def force(self, option: str) -> Checkpoint:
        """Resolve the open checkpoint with `option` even when it is not offered."""
        (idx,) = [i for i, cp in enumerate(self.checkpoints) if cp.status == "open"]
        self.checkpoints[idx] = replace(
            self.checkpoints[idx],
            status="resolved",
            decision_text=option,
            decided_source="mcp",
            resolved_at=self.clock.tick(),
        )
        self.add_command("checkpoint_decide", option)
        return self.checkpoints[idx]

    def overruled(self) -> list[FindingRecord]:
        return [f for v in self.verdicts for f in v.findings if f.status == "overruled"]


class _RecordingDelivery:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name: str) -> Callable[..., None]:
        def record(*args: object, **kwargs: object) -> None:
            self.calls.append(name)

        return record


class _ReviewHarness(_Harness):
    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path)
        self.store: _ReviewStore = _ReviewStore(self.store.run, self.clock)
        self.store.events = []
        self.delivery = _RecordingDelivery()
        self.worker = StepWorker(
            worker_id="worker-stub",
            store=cast(Store, self.store),
            provider=self.provider,
            git_manager=self.git,
            delivery=cast(DeliveryTransport, self.delivery),
            stage_root=tmp_path / "stage",
            lease_seconds=0,
        )

    def roles_after(self, n: int) -> list[str]:
        return [s.role for s in self.store.spawns[n:]]

    def kinds(self) -> list[CheckpointKind]:
        return [cp.kind for cp in self.store.checkpoints]

    def latest(self, name: str) -> int:
        return [a for a in self.store.artifacts if a.name == name][-1].id

    def assert_never_completed(self) -> None:
        assert self.run.status != "complete"
        assert not any(u.get("phase") == "planning_complete" for u in self.store.updates)


def _approved(tmp_path: Path) -> _ReviewHarness:
    h = _ReviewHarness(tmp_path)
    _to_design_model(h)
    h.store.decide("approve")
    return h


def _in_prompts(tmp_path: Path) -> _ReviewHarness:
    """Design approved; the spec_plan review approves on the next job."""
    h = _approved(tmp_path)
    h.provider.add("cold_reviewer", "spec_plan_review", _approving_reviewer)
    return h


def _finish(h: _ReviewHarness) -> None:
    h.provider.add("spellwright", "prompts", SPELL_OK)
    h.provider.add("cold_reviewer", "prompts_review", _approving_reviewer)


def _assert_fork(
    h: _ReviewHarness, phase: str, keys: list[str], signals: tuple[int, ...] = (7,)
) -> Checkpoint:
    cp = h.open_checkpoint()
    assert (cp.kind, h.run.phase, h.run.status) == ("genuine_fork", phase, "awaiting_human")
    assert _keys(cp) == keys and cp.signals == signals
    assert h.store.failed == []
    return cp


def _assert_forced_accept_refused(h: _ReviewHarness) -> None:
    spawns_before = len(h.store.spawns)
    h.store.force("accept")
    h.job()
    assert len(h.store.failed) == 1 and "accept refused" in h.store.failed[0]
    assert (h.run.status, h.run.phase) == ("failed", "failed")
    assert h.store.overruled() == []
    assert len(h.store.spawns) == spawns_before
    h.assert_never_completed()


# --- cold review binding and the prompts preflight ----------------------------------------------


def test_cold_verdict_binds_the_spec_and_a_failing_prompts_md_is_never_reviewed(
    tmp_path: Path,
) -> None:
    h = _in_prompts(tmp_path)
    h.provider.add("spellwright", "prompts", SPELL_MERGE, SPELL_OK)
    h.provider.add("cold_reviewer", "prompts_review", _approving_reviewer)
    n = len(h.store.spawns)
    h.job()

    assert h.roles_after(n) == ["cold_reviewer", "spellwright", "spellwright", "cold_reviewer"]
    spec_verdict, prompts_verdict = h.store.verdicts
    spec = h.planning_specs()[-1]
    assert check_spec_plan(spec.content_text, PLAN_OK) == ()
    assert (spec_verdict.review_mode, spec_verdict.artifact_version_id) == ("spec_plan", spec.id)
    assert spec_verdict.diff_sha == hashlib.sha256(SPEC_OK.encode()).hexdigest()
    failing, passing = [a for a in h.store.artifacts if a.name == "prompts.md"]
    assert failing.kind == "prompt" and failing.created_by_spawn_id is not None
    assert prompts_verdict.artifact_version_id == passing.id != failing.id
    first, second = h.provider.of("spellwright")
    assert MERGE_REPORT not in first.prompt and MERGE_REPORT in second.prompt
    assert (second.attempt_no, second.is_rework) == (2, True)
    reviewers = h.provider.of("cold_reviewer")
    assert [s.phase for s in reviewers] == ["spec_plan_review", "prompts_review"]
    assert [s.attempt_no for s in reviewers] == [1, 2]
    assert all(s.isolated and s.read_only for s in reviewers)
    assert sorted(p.name for p in Path(tmp_path / "stage").iterdir()) == []
    assert (h.run.status, h.run.phase) == ("complete", "planning_complete")


# --- bounce window after approval ---------------------------------------------------------------


def test_window_trace_two_revises_then_approve_then_a_fix_rework_runs(tmp_path: Path) -> None:
    h = _ReviewHarness(tmp_path)
    _to_design_model(h)
    for _ in range(2):
        h.store.decide("revise")
        h.provider.add("architect", "architecture", _architect())
        h.job()
        assert h.run.phase == "awaiting_design_model"
    assert h.count("architect") == 3
    h.store.decide("approve")
    h.provider.add(
        "cold_reviewer", "spec_plan_review", _blocking("spec-gap-1"), _approving_reviewer
    )
    h.provider.add("conductor", "spec_plan_review", _fix("spec-gap-1"))
    h.provider.add("architect", "architecture", _architect())
    _finish(h)
    h.job()

    rework = h.provider.of("architect")[-1]
    assert (rework.attempt_no, rework.is_rework, rework.override_reason) == (1, False, None)
    assert "spec-gap-1" in rework.prompt
    # The passing rework goes straight back to review: design stays approved, no new gate.
    assert h.kinds() == ["design_model"] * 3
    assert [s.phase for s in h.provider.of("cold_reviewer")].count("spec_plan_review") == 2
    (conductor,) = [s for s in h.provider.of("conductor") if s.phase != "triage"]
    assert conductor.phase == "spec_plan_review"
    assert (h.run.status, h.run.phase) == ("complete", "planning_complete")


# --- D-8, each route alone ----------------------------------------------------------------------


def test_all_overrule_marks_every_finding_and_advances_to_prompts(tmp_path: Path) -> None:
    h = _approved(tmp_path)
    h.provider.add("cold_reviewer", "spec_plan_review", _blocking("spec-gap-1", "spec-gap-2"))
    h.provider.add(
        "conductor",
        "spec_plan_review",
        _routes(
            ("spec-gap-1", "overrule", "covered by AC-1", ()),
            ("spec-gap-2", "overrule", "out of scope", ()),
        ),
    )
    _finish(h)
    h.job()

    reasons = {f.code: (f.status, f.overrule_reason) for f in h.store.verdicts[0].findings}
    assert reasons == {
        "spec-gap-1": ("overruled", "covered by AC-1"),
        "spec-gap-2": ("overruled", "out of scope"),
    }
    assert h.count("architect") == 1
    assert {"status": "running", "phase": "prompts"} in h.store.updates
    assert (h.run.status, h.run.phase) == ("complete", "planning_complete")


def test_fix_reworks_the_architect_with_the_finding(tmp_path: Path) -> None:
    h = _approved(tmp_path)
    h.provider.add(
        "cold_reviewer", "spec_plan_review", _blocking("spec-gap-1"), _approving_reviewer
    )
    h.provider.add("conductor", "spec_plan_review", _fix("spec-gap-1"))
    h.provider.add("architect", "architecture", _architect())
    _finish(h)
    h.job()

    assert h.count("architect") == 2
    assert "[spec-gap-1] spec.md: spec-gap-1 needs work" in h.provider.prompts("architect")[-1]
    assert h.store.overruled() == []
    second = h.store.verdicts[1]
    assert second.artifact_version_id == h.planning_specs()[-1].id
    assert (h.run.status, h.run.phase) == ("complete", "planning_complete")


def test_fork_opens_with_the_union_of_signals_and_accept_overrules(tmp_path: Path) -> None:
    h = _approved(tmp_path)
    h.provider.add("cold_reviewer", "spec_plan_review", _blocking("spec-gap-1", "spec-gap-2"))
    h.provider.add(
        "conductor",
        "spec_plan_review",
        _routes(("spec-gap-1", "fork", None, (2, 5)), ("spec-gap-2", "fork", None, (5, 7))),
    )
    h.job()
    cp = _assert_fork(h, "awaiting_spec_plan_fork", ["revise", "accept", "cancel"], (2, 5, 7))
    assert cp.question.startswith("[F-C1]")
    assert cp.artifact_version_id == h.planning_specs()[-1].id
    assert h.store.overruled() == []

    h.store.decide("accept")
    _finish(h)
    n = len(h.store.spawns)
    h.job()
    reason = f"operator accepted at checkpoint {cp.seq_no}"
    assert [(f.code, f.overrule_reason) for f in h.store.overruled()] == [
        ("spec-gap-1", reason),
        ("spec-gap-2", reason),
    ]
    assert h.roles_after(n)[0] == "spellwright"
    assert (h.run.status, h.run.phase) == ("complete", "planning_complete")


def test_fc1_accept_is_refused_once_a_newer_spec_exists(tmp_path: Path) -> None:
    """F-C1 offers `accept` unconditionally, so only the driver guard stops a stale accept."""
    h = _approved(tmp_path)
    h.provider.add("cold_reviewer", "spec_plan_review", _blocking("spec-gap-1"))
    h.provider.add("conductor", "spec_plan_review", _routes(("spec-gap-1", "fork", None, (3,))))
    h.job()
    _assert_fork(h, "awaiting_spec_plan_fork", ["revise", "accept", "cancel"], (3,))
    h.store.save_artifact(
        run_id=h.run.id, kind="spec", name="spec.md", content_text=SPEC_OK, created_by_spawn_id=2
    )
    h.store.decide("accept")
    h.job()
    assert "accept refused" in h.store.failed[0]
    assert h.store.overruled() == [] and h.count("spellwright") == 0
    h.assert_never_completed()


# --- D-8, mixed replies -------------------------------------------------------------------------


def test_fix_plus_overrule_persists_overrules_before_the_rework(tmp_path: Path) -> None:
    h = _approved(tmp_path)
    h.provider.add(
        "cold_reviewer",
        "spec_plan_review",
        _blocking("spec-gap-1", "spec-gap-2"),
        _approving_reviewer,
    )
    h.provider.add(
        "conductor",
        "spec_plan_review",
        _routes(("spec-gap-1", "fix", None, ()), ("spec-gap-2", "overrule", SECRET, ())),
    )
    h.provider.add("architect", "architecture", _architect())
    _finish(h)
    h.job()

    events = h.store.events
    overrule_at = events.index(("overrule", "spec-gap-2"))
    rework_at = [i for i, e in enumerate(events) if e == ("spawn", "architect")][1]
    assert overrule_at < rework_at
    notes = h.provider.prompts("architect")[-1]
    assert "spec-gap-1" in notes
    assert "spec-gap-2" not in notes and SECRET not in notes
    assert [(f.code, f.overrule_reason) for f in h.store.overruled()] == [("spec-gap-2", SECRET)]


def test_fork_plus_overrule_persists_overrules_then_opens_the_fork(tmp_path: Path) -> None:
    h = _approved(tmp_path)
    h.provider.add("cold_reviewer", "spec_plan_review", _blocking("spec-gap-1", "spec-gap-2"))
    h.provider.add(
        "conductor",
        "spec_plan_review",
        _routes(("spec-gap-1", "fork", None, (4,)), ("spec-gap-2", "overrule", "minor", ())),
    )
    h.job()

    events = h.store.events
    assert events.index(("overrule", "spec-gap-2")) < events.index(("checkpoint", "genuine_fork"))
    _assert_fork(h, "awaiting_spec_plan_fork", ["revise", "accept", "cancel"], (4,))
    assert [f.code for f in h.store.overruled()] == ["spec-gap-2"]
    assert h.count("architect") == 1

    # revise reworks with the still-raised blocker only.
    h.store.decide("revise")
    h.provider.add("architect", "architecture", _architect())
    h.provider.add("cold_reviewer", "spec_plan_review", _approving_reviewer)
    _finish(h)
    h.job()
    notes = h.provider.prompts("architect")[-1]
    assert "spec-gap-1" in notes and "spec-gap-2" not in notes


# --- spec_plan stage forks ----------------------------------------------------------------------


def test_spec_plan_fc4_after_a_fix_offers_no_accept_and_a_forced_accept_fails(
    tmp_path: Path,
) -> None:
    h = _approved(tmp_path)
    h.provider.add("cold_reviewer", "spec_plan_review", _blocking("spec-gap-1"))
    h.provider.add("conductor", "spec_plan_review", _fix("spec-gap-1"))
    h.provider.add("architect", "architecture", ARCH_BAD, ARCH_BAD, ARCH_BAD)
    h.job()

    assert h.count("architect") == 4
    cp = _assert_fork(h, "awaiting_spec_plan_fork", ["revise", "cancel"])
    assert cp.question.startswith("[F-C4]")
    assert cp.artifact_version_id == h.planning_specs()[-1].id
    _assert_forced_accept_refused(h)
    assert h.count("spellwright") == 0


def test_spec_plan_fc2_fourth_block_offers_accept_which_enters_prompts(tmp_path: Path) -> None:
    h = _approved(tmp_path)
    h.provider.add("cold_reviewer", "spec_plan_review", *[_blocking("spec-gap-1")] * 4)
    h.provider.add("conductor", "spec_plan_review", *[_fix("spec-gap-1")] * 4)
    h.provider.add("architect", "architecture", _architect(), _architect(), _architect())
    h.job()

    assert h.count("architect") == 4 and len(h.store.verdicts) == 4
    cp = _assert_fork(h, "awaiting_spec_plan_fork", ["revise", "accept", "cancel"])
    assert cp.question.startswith("[F-C2]")
    assert (
        cp.artifact_version_id
        == h.planning_specs()[-1].id
        == h.store.verdicts[-1].artifact_version_id
    )

    blocked_id = h.store.verdicts[-1].id
    h.store.decide("accept")
    _finish(h)
    n = len(h.store.spawns)
    h.job()
    reason = f"operator accepted at checkpoint {cp.seq_no}"
    assert [(f.verdict_id, f.overrule_reason) for f in h.store.overruled()] == [
        (blocked_id, reason)
    ]
    assert h.roles_after(n)[0] == "spellwright"
    assert (h.run.status, h.run.phase) == ("complete", "planning_complete")


# --- prompts stage forks ------------------------------------------------------------------------


def _prompts_fc4(tmp_path: Path) -> _ReviewHarness:
    h = _in_prompts(tmp_path)
    h.provider.add("spellwright", "prompts", SPELL_OK, SPELL_MERGE, SPELL_MERGE)
    h.provider.add("cold_reviewer", "prompts_review", _blocking("prompt-gap-1"))
    h.provider.add("conductor", "prompts_review", _fix("prompt-gap-1"))
    h.job()
    return h


def test_prompts_fc4_after_a_fix_opens_a_revise_cancel_fork(tmp_path: Path) -> None:
    h = _prompts_fc4(tmp_path)
    spells = h.provider.of("spellwright")
    assert [s.attempt_no for s in spells] == [1, 2, 3]
    assert "prompt-gap-1" in spells[1].prompt and MERGE_REPORT in spells[2].prompt
    cp = _assert_fork(h, "awaiting_prompts_fork", ["revise", "cancel"])
    assert cp.question.startswith("[F-C4]")
    assert cp.artifact_version_id == h.latest("prompts.md")
    h.assert_never_completed()


def test_prompts_fc4_forced_accept_fails_the_run(tmp_path: Path) -> None:
    h = _prompts_fc4(tmp_path)
    _assert_forced_accept_refused(h)


def test_prompts_fc2_offers_accept_which_ends_at_planning_complete(tmp_path: Path) -> None:
    h = _in_prompts(tmp_path)
    h.provider.add("spellwright", "prompts", SPELL_OK, SPELL_OK, SPELL_OK)
    h.provider.add("cold_reviewer", "prompts_review", *[_blocking("prompt-gap-1")] * 3)
    h.provider.add("conductor", "prompts_review", *[_fix("prompt-gap-1")] * 3)
    h.job()

    assert h.count("spellwright") == 3
    cp = _assert_fork(h, "awaiting_prompts_fork", ["revise", "accept", "cancel"])
    assert cp.question.startswith("[F-C2]")
    assert cp.artifact_version_id == h.latest("prompts.md")

    checkout = h.run.worktree_path
    h.store.decide("accept")
    h.job()
    reason = f"operator accepted at checkpoint {cp.seq_no}"
    assert [f.overrule_reason for f in h.store.overruled()] == [reason]
    assert h.count("spellwright") == 3
    assert (h.run.status, h.run.phase) == ("complete", "planning_complete")
    assert h.git.removed == [Path(str(checkout))]


def test_prompts_fc3_three_malformed_replies_open_an_unbound_fork(tmp_path: Path) -> None:
    h = _in_prompts(tmp_path)
    h.provider.add("spellwright", "prompts", MALFORMED, MALFORMED, MALFORMED)
    h.job()

    prompts = h.provider.prompts("spellwright")
    assert "spellwright reply is not valid JSON" in prompts[1] and SECRET not in prompts[1]
    cp = _assert_fork(h, "awaiting_prompts_fork", ["revise", "cancel"])
    assert cp.question.startswith("[F-C3]")
    assert cp.artifact_version_id is None
    assert [a for a in h.store.artifacts if a.name == "prompts.md"] == []
    assert h.run.status != "failed"


def test_prompts_fc3_after_a_block_offers_accept(tmp_path: Path) -> None:
    h = _in_prompts(tmp_path)
    h.provider.add("spellwright", "prompts", SPELL_OK, MALFORMED, MALFORMED)
    h.provider.add("cold_reviewer", "prompts_review", _blocking("prompt-gap-1"))
    h.provider.add("conductor", "prompts_review", _fix("prompt-gap-1"))
    h.job()

    cp = _assert_fork(h, "awaiting_prompts_fork", ["revise", "accept", "cancel"])
    assert cp.question.startswith("[F-C3]")
    assert (
        cp.artifact_version_id == h.latest("prompts.md") == h.store.verdicts[-1].artifact_version_id
    )


def test_fc6_three_malformed_adjudicate_replies_open_the_stage_fork(tmp_path: Path) -> None:
    h = _approved(tmp_path)
    h.provider.add("cold_reviewer", "spec_plan_review", _blocking("spec-gap-1"))
    h.provider.add("conductor", "spec_plan_review", "nope", "{}", MALFORMED)
    h.job()

    adjudicates = [s for s in h.provider.of("conductor") if s.phase == "spec_plan_review"]
    assert len(adjudicates) == planning.CONDUCTOR_ATTEMPTS
    cp = _assert_fork(h, "awaiting_spec_plan_fork", ["revise", "accept", "cancel"])
    assert cp.question.startswith("[F-C6]")
    assert h.run.status != "failed" and h.store.overruled() == []

    # revise: the operator routes every blocker to fix.
    h.store.decide("revise")
    h.provider.add("architect", "architecture", _architect())
    h.provider.add("cold_reviewer", "spec_plan_review", _approving_reviewer)
    _finish(h)
    h.job()
    assert "spec-gap-1" in h.provider.prompts("architect")[-1]
    assert (h.run.status, h.run.phase) == ("complete", "planning_complete")


# --- fail-closed and terminal state -------------------------------------------------------------


def test_a_verdict_with_the_wrong_diff_sha_fails_the_run(tmp_path: Path) -> None:
    h = _approved(tmp_path)
    h.provider.add("cold_reviewer", "spec_plan_review", _blocking("spec-gap-1", diff_sha="0" * 64))
    h.job()

    assert len(h.store.failed) == 1
    assert (h.run.status, h.run.phase) == ("failed", "failed")
    assert h.run.closed_at is not None
    assert "genuine_fork" not in h.kinds()
    assert h.store.verdicts == []
    assert h.store.spawns[-1].role == "cold_reviewer"
    assert h.count("conductor") == 1  # triage only


def test_a_lease_lost_during_the_cold_review_records_no_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = _approved(tmp_path)
    h.provider.add("cold_reviewer", "spec_plan_review", _approving_reviewer)

    def assert_active(self: object) -> None:
        if h.provider.of("cold_reviewer"):
            raise LeaseLostError("lease lost")

    monkeypatch.setattr(runner._LeaseHeartbeat, "assert_active", assert_active)
    h.job()
    assert h.count("cold_reviewer") == 1
    assert h.store.verdicts == [] and h.store.failed == []
    assert h.run.phase == "spec_plan_review"


def test_prompts_approval_ends_at_planning_complete_without_delivery_or_grill(
    tmp_path: Path,
) -> None:
    h = _in_prompts(tmp_path)
    _finish(h)
    checkout = h.run.worktree_path
    h.job()

    assert (h.run.status, h.run.phase) == ("complete", "planning_complete")
    assert h.run.worktree_path is None and h.run.closed_at is not None
    assert h.git.removed == [Path(str(checkout))]
    assert h.store.updates[-1] == {
        "status": "complete",
        "phase": "planning_complete",
        "clear_worktree_path": True,
        "closed": True,
    }
    assert h.delivery.calls == []
    assert "grill" not in h.kinds()
    assert h.count("conductor") == 1
    assert [v.decision for v in h.store.verdicts] == ["APPROVED", "APPROVED"]
    assert h.store.verdicts[1].artifact_version_id == h.latest("prompts.md")


def test_options_are_the_stored_fork_options(tmp_path: Path) -> None:
    """The stage fork stores exactly `fork_options`, so the store's option check is guard one."""
    h = _prompts_fc4(tmp_path)
    cp = h.open_checkpoint()
    expected = planning.fork_options(planning.ForkCause.PREFLIGHT_EXHAUSTED, False)
    assert cp.options == expected
    assert all(isinstance(o, CheckpointOption) for o in cp.options)


def test_a_failed_adjudicate_spawn_fails_the_run_without_retry(tmp_path: Path) -> None:
    """Only `ConductorOutputError` is retried; a spawn that did not complete fails the job."""
    h = _approved(tmp_path)
    h.provider.add("cold_reviewer", "spec_plan_review", _blocking("spec-gap-1"))
    h.provider.add(
        "conductor",
        "spec_plan_review",
        ProviderResult(status="failed", output_text="", usage=TokenUsage()),
    )
    h.job()
    assert [s.phase for s in h.provider.of("conductor")] == ["triage", "spec_plan_review"]
    assert (h.run.status, h.run.phase) == ("failed", "failed")
    assert "genuine_fork" not in h.kinds() and h.store.overruled() == []


def test_the_prompts_stage_refuses_a_spec_that_fails_check_spec_plan(tmp_path: Path) -> None:
    """w4: `check_prompts` trusts its spec, so the stage gates on `check_spec_plan` first."""
    h = _approved(tmp_path)
    # A newer planning spec.md that fails the spec rules, an APPROVED spec_plan verdict bound
    # to it and the run placed at `prompts`: only the check_spec_plan gate stands in the way.
    failing = h.store.save_artifact(
        run_id=h.run.id,
        kind="spec",
        name="spec.md",
        content_text=SPEC_OK.split("## Design-model summary")[0],
        created_by_spawn_id=2,
    )
    h.store.record_verdict(
        run_id=h.run.id,
        spawn_id=2,
        review_mode="spec_plan",
        decision="APPROVED",
        artifact_version_id=failing.id,
    )
    h.store.run = replace(h.store.run, phase="prompts")
    h.job()
    assert "check_spec_plan" in h.store.failed[0]
    assert h.count("spellwright") == 0 and h.count("cold_reviewer") == 0
    h.assert_never_completed()


def test_accept_is_refused_when_design_is_no_longer_approved(tmp_path: Path) -> None:
    """The accept guard's design clause alone: fork bound to the reviewed latest spec."""
    h = _approved(tmp_path)
    h.provider.add("cold_reviewer", "spec_plan_review", _blocking("spec-gap-1"))
    h.provider.add("conductor", "spec_plan_review", _routes(("spec-gap-1", "fork", None, (3,))))
    h.job()
    _assert_fork(h, "awaiting_spec_plan_fork", ["revise", "accept", "cancel"], (3,))
    h.store.seed_checkpoint(kind="design_model", question="Design?", decision="revise")
    h.store.decide("accept")
    h.job()
    assert "accept refused" in h.store.failed[0]
    assert h.store.overruled() == [] and h.count("spellwright") == 0
    h.assert_never_completed()


# --- seeded replay branches ---------------------------------------------------------------------


def _seed_verdict(
    h: _ReviewHarness,
    decision: VerdictDecision,
    *findings: tuple[str, FindingSeverity],
    mode: Literal["spec_plan", "prompts"] = "spec_plan",
    bound_to: int | None = None,
) -> VerdictRecord:
    """A verdict as a dead job left it, bound to the latest planning spec unless `bound_to`."""
    return h.store.record_verdict(
        run_id=h.run.id,
        spawn_id=2,
        review_mode=mode,
        decision=decision,
        findings=[
            FindingInput(
                code=code,
                severity=severity,
                root_domain="requirements",
                anchor_path="spec.md",
                anchor_quote="Atlas writes",
                summary=f"{code} needs work",
            )
            for code, severity in findings
        ],
        artifact_version_id=h.planning_specs()[-1].id if bound_to is None else bound_to,
    )


def _seed_spawn(h: _ReviewHarness, role: str, phase: str) -> int:
    rec = h.store.start_spawn(
        run_id=h.run.id,
        role=role,
        host="claude",
        configured_model="sonnet",
        actual_model="sonnet",
        attempt_no=1,
        phase=phase,
    )
    h.store.finish_spawn(rec.id, status="complete")
    return int(rec.id)


_KINDS: dict[str, ArtifactKind] = {"spec.md": "spec", "plan.md": "plan", "prompts.md": "prompt"}


def _seed_planning(h: _ReviewHarness, name: str, text: str) -> ArtifactVersion:
    """A planning version, as if the Architect's or Spellwright's spawn saved it."""
    return h.store.save_artifact(
        run_id=h.run.id, kind=_KINDS[name], name=name, content_text=text, created_by_spawn_id=2
    )


def _at(h: _ReviewHarness, phase: str) -> None:
    h.store.run = replace(h.store.run, phase=phase)


def _assert_refused(h: _ReviewHarness, message: str, role: str) -> None:
    assert len(h.store.failed) == 1 and message in h.store.failed[0], h.store.failed
    assert h.provider.of(role) == []
    h.assert_never_completed()


def test_a_resumed_review_with_every_blocker_overruled_advances_without_adjudicate(
    tmp_path: Path,
) -> None:
    """The job died after persisting every overrule: `_adjudicate` advances on stored state."""
    h = _approved(tmp_path)
    verdict = _seed_verdict(h, "BLOCKED", ("spec-gap-1", "blocker"), ("spec-note-1", "warning"))
    h.store.overrule_findings(verdict.id, {"spec-gap-1": "covered by AC-1"})
    _at(h, "spec_plan_review")
    _finish(h)
    h.job()

    assert [s.phase for s in h.provider.of("conductor")] == ["triage"]
    assert [s.phase for s in h.provider.of("cold_reviewer")] == ["prompts_review"]
    assert {f.code: f.status for f in h.store.verdicts[0].findings} == {
        "spec-gap-1": "overruled",
        "spec-note-1": "raised",
    }
    assert {"status": "running", "phase": "prompts"} in h.store.updates
    assert (h.run.status, h.run.phase) == ("complete", "planning_complete")


def test_a_verdict_already_bound_to_the_latest_spec_is_reused(tmp_path: Path) -> None:
    h = _approved(tmp_path)
    _seed_verdict(h, "APPROVED")
    _at(h, "spec_plan_review")
    _finish(h)
    h.job()

    assert [s.phase for s in h.provider.of("cold_reviewer")] == ["prompts_review"]
    assert [v.review_mode for v in h.store.verdicts] == ["spec_plan", "prompts"]
    assert (h.run.status, h.run.phase) == ("complete", "planning_complete")


def test_a_passing_third_prompts_round_resumes_at_review_without_a_spellwright(
    tmp_path: Path,
) -> None:
    """The window is spent and its last spawn saved a passing prompts.md nobody reviewed."""
    h = _approved(tmp_path)
    _seed_verdict(h, "APPROVED")
    last = [_seed_spawn(h, "spellwright", "prompts") for _ in range(3)][-1]
    seeded = h.store.save_artifact(
        run_id=h.run.id,
        kind="prompt",
        name="prompts.md",
        content_text=PROMPTS_OK,
        created_by_spawn_id=last,
    )
    _at(h, "prompts")
    h.provider.add("cold_reviewer", "prompts_review", _approving_reviewer)
    h.job()

    assert h.provider.of("spellwright") == [] and h.count("spellwright") == 3
    (prompts_verdict,) = [v for v in h.store.verdicts if v.review_mode == "prompts"]
    assert prompts_verdict.artifact_version_id == seeded.id
    assert "genuine_fork" not in h.kinds()
    assert (h.run.status, h.run.phase) == ("complete", "planning_complete")


# --- each gate clause alone ---------------------------------------------------------------------


@pytest.mark.parametrize("clause", ["design", "no_verdict", "stale_verdict", "raised_blocker"])
def test_the_prompts_gate_refuses_on_each_clause_alone(tmp_path: Path, clause: str) -> None:
    """Spec and plan pass `check_spec_plan` in every case; one other clause fails."""
    h = _approved(tmp_path)
    if clause == "design":
        _seed_verdict(h, "APPROVED")
        h.store.seed_checkpoint(kind="design_model", question="Design?", decision="revise")
    elif clause == "stale_verdict":
        _seed_verdict(h, "APPROVED")
        _seed_planning(h, "spec.md", SPEC_OK)
    elif clause == "raised_blocker":
        _seed_verdict(h, "BLOCKED", ("spec-gap-1", "blocker"))
    _at(h, "prompts")
    h.job()
    _assert_refused(h, "a design-approved spec.md that passed its cold review", "spellwright")


def test_a_spec_plan_review_never_runs_before_design_approval(tmp_path: Path) -> None:
    h = _approved(tmp_path)
    h.store.seed_checkpoint(kind="design_model", question="Design?", decision="revise")
    _at(h, "spec_plan_review")
    h.job()
    _assert_refused(h, "never runs before design approval", "cold_reviewer")


def test_a_spec_plan_pair_that_fails_preflight_is_never_reviewed(tmp_path: Path) -> None:
    h = _approved(tmp_path)
    _seed_planning(h, "spec.md", SPEC_OK)
    _seed_planning(h, "plan.md", PLAN_UNMAPPED)
    _at(h, "spec_plan_review")
    h.job()
    _assert_refused(h, "spec.md has no planning version that passed preflight", "cold_reviewer")


def test_a_prompts_md_that_fails_preflight_is_never_reviewed(tmp_path: Path) -> None:
    h = _approved(tmp_path)
    _seed_verdict(h, "APPROVED")
    _seed_planning(h, "prompts.md", PROMPTS_MERGE)
    _at(h, "prompts_review")
    h.job()
    _assert_refused(h, "prompts.md has no planning version that passed preflight", "cold_reviewer")


# --- warnings -----------------------------------------------------------------------------------


def test_accept_overrules_the_raised_blockers_and_leaves_a_warning_alone(tmp_path: Path) -> None:
    h = _approved(tmp_path)
    h.provider.add(
        "cold_reviewer",
        "spec_plan_review",
        _reviewer("BLOCKED", ("spec-gap-1", "blocker"), ("spec-note-1", "warning")),
    )
    h.provider.add("conductor", "spec_plan_review", _routes(("spec-gap-1", "fork", None, (3,))))
    h.job()
    cp = _assert_fork(h, "awaiting_spec_plan_fork", ["revise", "accept", "cancel"], (3,))

    h.store.decide("accept")
    _finish(h)
    h.job()
    reason = f"operator accepted at checkpoint {cp.seq_no}"
    assert {f.code: (f.status, f.overrule_reason) for f in h.store.verdicts[0].findings} == {
        "spec-gap-1": ("overruled", reason),
        "spec-note-1": ("raised", None),
    }
    assert (h.run.status, h.run.phase) == ("complete", "planning_complete")


def test_approved_with_warnings_advances_both_stages_without_adjudicate(tmp_path: Path) -> None:
    h = _approved(tmp_path)
    warned = _reviewer("APPROVED_WITH_WARNINGS", ("note-1", "warning"))
    h.provider.add("cold_reviewer", "spec_plan_review", warned)
    h.provider.add("spellwright", "prompts", SPELL_OK)
    h.provider.add("cold_reviewer", "prompts_review", warned)
    h.job()

    assert [s.phase for s in h.provider.of("conductor")] == ["triage"]
    assert [v.decision for v in h.store.verdicts] == ["APPROVED_WITH_WARNINGS"] * 2
    assert [f.status for v in h.store.verdicts for f in v.findings] == ["raised", "raised"]
    assert "genuine_fork" not in h.kinds()
    assert (h.run.status, h.run.phase) == ("complete", "planning_complete")


# --- AC-4, spec_plan half after approval --------------------------------------------------------


def test_a_failing_architect_rework_is_never_reviewed_and_the_passing_one_is(
    tmp_path: Path,
) -> None:
    h = _approved(tmp_path)
    h.provider.add(
        "cold_reviewer", "spec_plan_review", _blocking("spec-gap-1"), _approving_reviewer
    )
    h.provider.add("conductor", "spec_plan_review", _fix("spec-gap-1"))
    h.provider.add("architect", "architecture", ARCH_BAD, _architect())
    _finish(h)
    n = len(h.store.spawns)
    h.job()

    assert h.roles_after(n) == [
        "cold_reviewer",
        "conductor",
        "architect",
        "architect",
        "cold_reviewer",
        "spellwright",
        "cold_reviewer",
    ]
    first, failing, passing = h.planning_specs()
    plans = [a for a in h.store.artifacts if a.name == "plan.md"]
    assert check_spec_plan(failing.content_text, plans[-2].content_text) != ()
    assert check_spec_plan(passing.content_text, plans[-1].content_text) == ()
    assert UNMAPPED_REPORT in h.provider.prompts("architect")[-1]
    spec_verdicts = [v for v in h.store.verdicts if v.review_mode == "spec_plan"]
    assert [v.artifact_version_id for v in spec_verdicts] == [first.id, passing.id]
    assert failing.id not in {v.artifact_version_id for v in h.store.verdicts}
    assert (h.run.status, h.run.phase) == ("complete", "planning_complete")
