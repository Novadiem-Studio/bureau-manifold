"""Planning workflows end to end against Postgres (run-local AC-7, AC-8, AC-9, AC-11, AC-12,
AC-13).

`control_plane` creates and decides; `StepWorker.step_once` drives; every assertion reads back
through the real `Store`. A scripted provider answers every spawn from per-key FIFO queues, so
no test reaches a real CLI, a paid API or the network. The Git origin is a local bare repo.

Shape of one run: `create_run` then `step_once` runs checkout, triage and the producers up to the
`design_model` park. After `approve`, one more `step_once` runs review, adjudicate, any rework,
re-review, the prompts stage and the close (or parks at a fork).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest

from bureau.models import (
    ArtifactKind,
    ArtifactVersion,
    Checkpoint,
    CheckpointKind,
    SpawnRecord,
    TokenUsage,
    WorkflowId,
)
from bureau.providers.base import ProviderResult, SpawnSpec
from bureau.providers.external_context import NullExternalContextBridge
from bureau.repositories.postgres import PostgresStore
from bureau.rules.interview import SPEC_SLOTS
from bureau.services import control_plane, interviews
from bureau.worker.git_ops import GitWorktreeManager
from bureau.worker.github_delivery import LocalBareRepoDeliveryTransport
from bureau.worker.runner import StepWorker
from tests.api.test_mcp_and_e2e_build_review_cold import _init_bare_repo_with_seed_code
from tests.worker.test_planning_producer_unit import (
    _analizer,
    _approving_reviewer,
    _architect,
    _triage,
)
from tests.worker.test_planning_review_unit import _blocking, _routes

pytestmark = pytest.mark.postgres

GITHUB_REPO = "acme-org/atlas-service"
PROJECT = "atlas-service"

SPEC_V1 = """# Spec: Atlas ledger export

## Requirements

Atlas writes one ledger line per account each night.

## Acceptance criteria

- **AC-1** One line per account.

## Architecture

A pure line formatter and one repository read.

## Design-model summary

Lines are keyed by account and day.
"""
SPEC_V2 = SPEC_V1.replace(
    "Atlas writes one ledger line per account each night.\n",
    "Atlas writes one ledger line per account each night.\n"
    "An account with no entries still gets a zero line.\n",
)
PLAN_V1 = "# Plan\n\n## Phase 1: lines\n\nBuild the line formatter for AC-1.\n"
PLAN_V2 = PLAN_V1 + "\nCover the zero-line account for AC-1.\n"
ANALIZER_SPEC = SPEC_V1.replace("## Architecture", "## Open questions\n\nNone.\n\n## Architecture")
PROMPTS_V1 = "# Prompts\n\n## 01 lines\n\nBuild the line formatter for AC-1.\n"

Reply = str | Callable[[SpawnSpec], str]


@dataclass(frozen=True)
class _Call:
    key: str
    role: str
    spec_phase: str | None
    run_phase: str
    prompt: str


class _ScriptedPlanningProvider:
    """Answers each spawn from the FIFO queue of its key and records every call.

    Keys: producers by role; the Conductor by its prompt header (`triage` / `adjudicate`); the
    reviewer by which primary is staged in its packet. Dispatch never reads `spec.phase`, so a
    wrong phase fails an assertion, not the dispatch. The shared unit-test reviewer replies do
    read `spec.phase` to pick the primary, so a wrong reviewer phase also fails the verdict's
    manifest check. An unscripted spawn raises.
    """

    def __init__(self, store: PostgresStore) -> None:
        self._store = store
        self._queues: dict[str, list[Reply]] = {}
        self.calls: list[_Call] = []

    def script(self, key: str, *replies: Reply) -> None:
        self._queues.setdefault(key, []).extend(replies)

    def assert_drained(self) -> None:
        assert {k: len(q) for k, q in self._queues.items() if q} == {}

    def _key(self, spec: SpawnSpec) -> str:
        if spec.role == "conductor":
            if spec.prompt.startswith("Conductor mode: triage."):
                return "triage"
            if spec.prompt.startswith("Conductor mode: adjudicate."):
                return "adjudicate"
            raise AssertionError("unexpected conductor mode")
        if spec.role == "cold_reviewer":
            return "review_prompts" if (spec.cwd / "prompts.md").exists() else "review_spec_plan"
        return spec.role

    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        key = self._key(spec)
        run = self._store.get_run_by_id(spec.run_id)
        assert run is not None
        self.calls.append(_Call(key, spec.role, spec.phase, run.phase, spec.prompt))
        queue = self._queues.get(key)
        if not queue:
            raise AssertionError(f"unscripted {key} spawn")
        reply = queue.pop(0)
        text = reply if isinstance(reply, str) else reply(spec)
        return ProviderResult(
            status="complete",
            output_text=text,
            usage=TokenUsage(turns=1, input_tokens=100, output_tokens=40),
        )


def _spellwright(prompts_md: str) -> str:
    return json.dumps({"prompts_md": prompts_md})


@dataclass
class _Harness:
    store: PostgresStore
    worker: StepWorker
    provider: _ScriptedPlanningProvider


@pytest.fixture()
def harness(store: PostgresStore, tmp_path: Path) -> _Harness:
    bare_repo = _init_bare_repo_with_seed_code(tmp_path)
    stage_root = tmp_path / "stage"
    stage_root.mkdir()
    provider = _ScriptedPlanningProvider(store)
    worker = StepWorker(
        worker_id="worker-planning-e2e",
        store=store,
        provider=provider,
        git_manager=GitWorktreeManager(
            mirrors_root=tmp_path / "mirrors",
            worktrees_root=tmp_path / "worktrees",
            repo_url_resolver={GITHUB_REPO: str(bare_repo)},
        ),
        delivery=LocalBareRepoDeliveryTransport({GITHUB_REPO: bare_repo}),
        stage_root=stage_root,
    )
    store.upsert_project(slug=PROJECT, github_repo=GITHUB_REPO)
    return _Harness(store, worker, provider)


def _create(h: _Harness, slug: str, workflow: WorkflowId) -> int:
    run = control_plane.create_run(
        h.store,
        slug=slug,
        project_slug=PROJECT,
        title="Atlas ledger export",
        workflow=workflow,
        initial_prompt="Export one ledger line per account each night.",
    )
    return run.id


def _step_until_idle(h: _Harness) -> None:
    assert h.worker.step_once() is True
    assert h.worker.step_once() is False


def _decide(h: _Harness, run_id: int, kind: CheckpointKind, decision: str) -> Checkpoint:
    (open_cp,) = [cp for cp in h.store.list_checkpoints(run_id, open_only=True) if cp.kind == kind]
    decided, applied = control_plane.decide_checkpoint(
        h.store, checkpoint_id=open_cp.id, decision=decision, source="mcp"
    )
    assert applied is True
    return decided


def _spawns(h: _Harness, run_id: int) -> list[SpawnRecord]:
    return sorted(h.store.list_spawns(run_id), key=lambda s: s.id)


def _role_phases(h: _Harness, run_id: int) -> list[tuple[str, str | None]]:
    return [(s.role, s.phase) for s in _spawns(h, run_id)]


def _status(h: _Harness, run_id: int) -> tuple[str, str]:
    run = h.store.get_run_by_id(run_id)
    assert run is not None
    return run.status, run.phase


def _artifact(
    h: _Harness, run_id: int, kind: ArtifactKind, name: str, version: int
) -> ArtifactVersion:
    found = [
        a
        for a in h.store.list_artifacts(run_id)
        if a.kind == kind and a.name == name and a.version_no == version
    ]
    assert len(found) == 1, (kind, name, version)
    return found[0]


def _latest_no(rows: Sequence[ArtifactVersion], name: str) -> int:
    return max(a.version_no for a in rows if a.name == name)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _after(spawns: Sequence[SpawnRecord], anchor: SpawnRecord) -> list[SpawnRecord]:
    return [s for s in spawns if s.id > anchor.id]


def _adjudicate_spawn(spawns: Sequence[SpawnRecord], phase: str) -> SpawnRecord:
    (spawn,) = [s for s in spawns if s.role == "conductor" and s.phase == phase]
    return spawn


def _assert_calls_match_spawns_for(h: _Harness, *run_ids: int) -> None:
    """AC-13: one provider call per spawn row of `run_ids`, in order; each row's phase is the
    phase the run was in when that spawn ran, and the phase the spec carried."""
    spawns = sorted((s for r in run_ids for s in h.store.list_spawns(r)), key=lambda s: s.id)
    calls = h.provider.calls
    assert [(c.role, c.run_phase) for c in calls] == [(s.role, s.phase) for s in spawns]
    assert all(c.spec_phase == c.run_phase for c in calls)
    assert all(s.phase is not None for s in spawns)


def _assert_calls_match_spawns(h: _Harness, run_id: int) -> None:
    _assert_calls_match_spawns_for(h, run_id)


# --- AC-9, AC-8 fix, AC-12, AC-13: execute-plan --------------------------------------------------

EXECUTE_PLAN_FIX_PHASES = [
    ("conductor", "triage"),
    ("architect", "architecture"),
    ("cold_reviewer", "spec_plan_review"),
    ("conductor", "spec_plan_review"),
    ("architect", "architecture"),
    ("cold_reviewer", "spec_plan_review"),
    ("spellwright", "prompts"),
    ("cold_reviewer", "prompts_review"),
]


def test_execute_plan_fix_bounce_keeps_v1_saves_v2_and_closes(harness: _Harness) -> None:
    h = harness
    p = h.provider
    p.script("triage", _triage("execute-plan"))
    p.script("architect", _architect(SPEC_V1, PLAN_V1), _architect(SPEC_V2, PLAN_V2))
    p.script("review_spec_plan", _blocking("spec-gap-1"), _approving_reviewer)
    p.script("adjudicate", _routes(("spec-gap-1", "fix", None, ())))
    p.script("spellwright", _spellwright(PROMPTS_V1))
    p.script("review_prompts", _approving_reviewer)
    run_id = _create(h, "20261226-ledger-fix", "execute-plan")

    _step_until_idle(h)
    assert _status(h, run_id) == ("awaiting_human", "awaiting_design_model")
    parked = h.store.get_run_by_id(run_id)
    assert parked is not None and parked.worktree_path is not None
    checkout = Path(parked.worktree_path)
    assert checkout.exists()
    files: tuple[tuple[ArtifactKind, str, str], ...] = (
        ("spec", "spec.md", SPEC_V2),
        ("plan", "plan.md", PLAN_V2),
    )
    v1 = {name: _artifact(h, run_id, kind, name, 1) for kind, name, _ in files}
    before = {name: (a.sha256, a.content_text) for name, a in v1.items()}
    assert before == {"spec.md": (_sha(SPEC_V1), SPEC_V1), "plan.md": (_sha(PLAN_V1), PLAN_V1)}

    _decide(h, run_id, "design_model", "approve")
    _step_until_idle(h)
    p.assert_drained()

    # AC-9: v1 untouched, v2 saved, a non-empty diff for both; the run closed and cleaned up.
    for kind, name, v2_text in files:
        again = _artifact(h, run_id, kind, name, 1)
        assert (again.sha256, again.content_text) == before[name]
        assert again == v1[name]
        v2 = _artifact(h, run_id, kind, name, 2)
        assert v2.content_text == v2_text
        assert v2.created_by_spawn_id is not None
        diff = control_plane.diff_artifacts(
            h.store,
            run_slug="20261226-ledger-fix",
            kind=kind,
            name=name,
            from_version=1,
            to_version=2,
        )
        assert diff.unified_diff.strip() != ""
    run = h.store.get_run_by_id(run_id)
    assert run is not None
    assert (run.status, run.phase) == ("complete", "planning_complete")
    assert run.closed_at is not None
    assert run.worktree_path is None
    assert not checkout.exists()

    # AC-8 fix: the adjudicate spawn routes the Architect next, its prompt names the blocker, and
    # the finding stays raised.
    spawns = _spawns(h, run_id)
    adjudicate = _adjudicate_spawn(spawns, "spec_plan_review")
    nxt = _after(spawns, adjudicate)[0]
    assert (nxt.role, nxt.phase) == ("architect", "architecture")
    _assert_calls_match_spawns(h, run_id)
    (rework_call,) = [c for c, s in zip(h.provider.calls, spawns, strict=True) if s.id == nxt.id]
    assert "spec-gap-1" in rework_call.prompt
    first_verdict = min(
        (v for v in h.store.list_verdicts(run_id) if v.review_mode == "spec_plan"),
        key=lambda v: v.id,
    )
    assert [(f.code, f.status, f.overrule_reason) for f in first_verdict.findings] == [
        ("spec-gap-1", "raised", None)
    ]

    # AC-12: each verdict binds the version it reviewed, and diff_sha hashes that version's text.
    verdicts = sorted(h.store.list_verdicts(run_id), key=lambda v: v.id)
    reviewed = [
        _artifact(h, run_id, "spec", "spec.md", 1),
        _artifact(h, run_id, "spec", "spec.md", 2),
        _artifact(h, run_id, "prompt", "prompts.md", 1),
    ]
    assert [(v.review_mode, v.decision) for v in verdicts] == [
        ("spec_plan", "BLOCKED"),
        ("spec_plan", "APPROVED"),
        ("prompts", "APPROVED"),
    ]
    for verdict, artifact in zip(verdicts, reviewed, strict=True):
        assert verdict.artifact_version_id == artifact.id
        assert verdict.diff_sha == _sha(artifact.content_text)
        assert verdict.git_head_sha is None

    # AC-13: every spawn row carries the phase it ran in.
    assert _role_phases(h, run_id) == EXECUTE_PLAN_FIX_PHASES
    assert [s.attempt_no for s in spawns if s.role == "cold_reviewer"] == [1, 2, 3]
    assert [cp.kind for cp in h.store.list_checkpoints(run_id)] == ["design_model"]


# --- AC-9, feature variant -----------------------------------------------------------------------


def test_feature_fix_bounce_adds_one_version_and_keeps_every_earlier_row(
    harness: _Harness,
) -> None:
    h = harness
    p = h.provider
    p.script("triage", _triage("feature"))
    p.script("analizer", _analizer(ANALIZER_SPEC))
    p.script("architect", _architect(SPEC_V1, PLAN_V1), _architect(SPEC_V2, PLAN_V2))
    p.script("review_spec_plan", _blocking("spec-gap-1"), _approving_reviewer)
    p.script("adjudicate", _routes(("spec-gap-1", "fix", None, ())))
    p.script("spellwright", _spellwright(PROMPTS_V1))
    p.script("review_prompts", _approving_reviewer)
    run_id = _create(h, "20261226-ledger-feature", "feature")

    _step_until_idle(h)
    assert _status(h, run_id) == ("awaiting_human", "awaiting_design_model")
    before = h.store.list_artifacts(run_id)
    before_latest = {name: _latest_no(before, name) for name in ("spec.md", "plan.md")}

    _decide(h, run_id, "design_model", "approve")
    _step_until_idle(h)
    p.assert_drained()

    after = h.store.list_artifacts(run_id)
    for name, latest in before_latest.items():
        assert _latest_no(after, name) == latest + 1
        newest = [a for a in after if a.name == name and a.version_no == latest + 1]
        assert len(newest) == 1 and newest[0].created_by_spawn_id is not None
    after_by_id = {a.id: a for a in after}
    for row in before:
        assert after_by_id[row.id] == row
    assert _status(h, run_id) == ("complete", "planning_complete")
    assert _role_phases(h, run_id) == [
        ("conductor", "triage"),
        ("analizer", "analysis"),
        *EXECUTE_PLAN_FIX_PHASES[1:],
    ]
    _assert_calls_match_spawns(h, run_id)


# --- AC-7: triage mismatch parks at `routine`; `shift` and `keep` -------------------------------


def test_triage_mismatch_parks_at_routine_then_shift_and_keep(harness: _Harness) -> None:
    h = harness
    p = h.provider

    p.script("triage", _triage("execute-plan"))
    p.script("architect", _architect(SPEC_V1, PLAN_V1))
    shifted = _create(h, "20261226-ledger-shift", "feature")
    _step_until_idle(h)
    assert _status(h, shifted) == ("awaiting_human", "awaiting_triage_decision")
    (routine,) = h.store.list_checkpoints(shifted, open_only=True)
    assert routine.kind == "routine"
    assert [o.option_key for o in routine.options] == ["keep", "shift"]
    assert _role_phases(h, shifted) == [("conductor", "triage")]

    _decide(h, shifted, "routine", "shift")
    _step_until_idle(h)
    run = h.store.get_run_by_id(shifted)
    assert run is not None and run.workflow == "execute-plan"
    spawns = _spawns(h, shifted)
    assert (spawns[1].role, spawns[1].phase) == ("architect", "architecture")
    assert _status(h, shifted) == ("awaiting_human", "awaiting_design_model")

    p.script("triage", _triage("execute-plan"))
    p.script("analizer", _analizer(ANALIZER_SPEC))
    p.script("architect", _architect(SPEC_V1, PLAN_V1))
    kept = _create(h, "20261226-ledger-keep", "feature")
    _step_until_idle(h)
    assert _status(h, kept) == ("awaiting_human", "awaiting_triage_decision")
    _decide(h, kept, "routine", "keep")
    _step_until_idle(h)
    run = h.store.get_run_by_id(kept)
    assert run is not None and run.workflow == "feature"
    spawns = _spawns(h, kept)
    assert (spawns[1].role, spawns[1].phase) == ("analizer", "analysis")
    p.assert_drained()
    _assert_calls_match_spawns_for(h, shifted, kept)


# --- AC-8: `overrule` and `fork` routes ----------------------------------------------------------


def _blocked_at_spec_plan(h: _Harness, slug: str, adjudicate: str) -> int:
    """An execute-plan run approved at `design_model` whose spec_plan review blocks on
    `spec-gap-1` and `plan-drift-2`, adjudicated with `adjudicate`."""
    p = h.provider
    p.script("triage", _triage("execute-plan"))
    p.script("architect", _architect(SPEC_V1, PLAN_V1))
    p.script("review_spec_plan", _blocking("spec-gap-1", "plan-drift-2"))
    p.script("adjudicate", adjudicate)
    run_id = _create(h, slug, "execute-plan")
    _step_until_idle(h)
    assert _status(h, run_id) == ("awaiting_human", "awaiting_design_model")
    _decide(h, run_id, "design_model", "approve")
    _step_until_idle(h)
    return run_id


def test_all_overrule_persists_reasons_and_advances_to_prompts(harness: _Harness) -> None:
    h = harness
    h.provider.script("spellwright", _spellwright(PROMPTS_V1))
    h.provider.script("review_prompts", _approving_reviewer)
    run_id = _blocked_at_spec_plan(
        h,
        "20261226-ledger-overrule",
        _routes(
            ("spec-gap-1", "overrule", "already covered elsewhere", ()),
            ("plan-drift-2", "overrule", "out of scope for this run", ()),
        ),
    )
    h.provider.assert_drained()

    (verdict,) = [v for v in h.store.list_verdicts(run_id) if v.review_mode == "spec_plan"]
    assert sorted((f.code, f.status, f.overrule_reason) for f in verdict.findings) == [
        ("plan-drift-2", "overruled", "out of scope for this run"),
        ("spec-gap-1", "overruled", "already covered elsewhere"),
    ]
    spawns = _spawns(h, run_id)
    adjudicate = _adjudicate_spawn(spawns, "spec_plan_review")
    nxt = _after(spawns, adjudicate)[0]
    assert (nxt.role, nxt.phase) == ("spellwright", "prompts")
    assert [s for s in spawns if s.id > verdict.spawn_id and s.role == "architect"] == []
    checkpoints = h.store.list_checkpoints(run_id)
    assert [cp for cp in checkpoints if cp.kind == "genuine_fork"] == []
    assert _status(h, run_id) == ("complete", "planning_complete")
    _assert_calls_match_spawns(h, run_id)


def test_fork_parks_with_the_union_of_signals_bound_to_the_reviewed_spec(
    harness: _Harness,
) -> None:
    h = harness
    run_id = _blocked_at_spec_plan(
        h,
        "20261226-ledger-fork",
        _routes(
            ("spec-gap-1", "fork", None, (2, 5)),
            ("plan-drift-2", "fork", None, (5, 7)),
        ),
    )
    h.provider.assert_drained()

    run = h.store.get_run_by_id(run_id)
    assert run is not None
    assert (run.status, run.phase) == ("awaiting_human", "awaiting_spec_plan_fork")
    (fork,) = h.store.list_checkpoints(run_id, open_only=True)
    assert fork.kind == "genuine_fork"
    assert sorted(fork.signals) == [2, 5, 7]
    assert [o.option_key for o in fork.options] == ["revise", "accept", "cancel"]
    (verdict,) = h.store.list_verdicts(run_id)
    reviewed = _artifact(h, run_id, "spec", "spec.md", 1)
    assert verdict.artifact_version_id == reviewed.id
    assert fork.artifact_version_id == reviewed.id
    assert sorted((f.code, f.status) for f in verdict.findings) == [
        ("plan-drift-2", "raised"),
        ("spec-gap-1", "raised"),
    ]
    spawns = _spawns(h, run_id)
    adjudicate = _adjudicate_spawn(spawns, "spec_plan_review")
    assert _after(spawns, adjudicate) == []
    assert spawns[-1] == adjudicate
    _assert_calls_match_spawns(h, run_id)


# --- AC-11: FR-11 both paths ---------------------------------------------------------------------


def _grills(h: _Harness, run_id: int) -> list[Checkpoint]:
    return [cp for cp in h.store.list_checkpoints(run_id) if cp.kind == "grill"]


def test_run_create_feature_run_reaches_design_model_without_grill(harness: _Harness) -> None:
    h = harness
    p = h.provider
    p.script("triage", _triage("feature"))
    p.script("analizer", _analizer(ANALIZER_SPEC))
    p.script("architect", _architect(SPEC_V1, PLAN_V1))
    run_id = _create(h, "20261226-ledger-direct", "feature")

    _step_until_idle(h)
    p.assert_drained()
    assert _status(h, run_id) == ("awaiting_human", "awaiting_design_model")
    assert _grills(h, run_id) == []
    assert h.store.list_run_decisions(run_id) == []
    assert [cp.kind for cp in h.store.list_checkpoints(run_id)] == ["design_model"]
    assert _role_phases(h, run_id) == [
        ("conductor", "triage"),
        ("analizer", "analysis"),
        ("architect", "architecture"),
    ]
    _assert_calls_match_spawns(h, run_id)


def test_interview_run_plans_from_the_ratified_spec_and_closes_with_one_grill(
    harness: _Harness,
) -> None:
    """AC-11 (b) and (c) on the interview path, through `planning_complete`."""
    h = harness
    p = h.provider
    slug = "20261226-ledger-interview"
    started = interviews.start_interview(
        h.store,
        NullExternalContextBridge(),
        slug=slug,
        project_slug=PROJECT,
        title="Atlas ledger export",
        workflow="feature",
        initial_prompt="Export one ledger line per account each night.",
    )
    run_id = started.state.run.id
    interviews.answer_interview(
        h.store,
        run_slug=slug,
        answers=[(slot, f"The {slot} for the ledger export.") for slot in SPEC_SLOTS],
        question="Which accounts are in scope?",
        source="mcp",
        actor="operator",
    )
    finished = interviews.finish_interview(h.store, run_slug=slug)
    draft = finished.spec
    assert (draft.version_no, draft.created_by_spawn_id) == (1, None)
    _, applied = control_plane.decide_checkpoint(
        h.store, checkpoint_id=finished.checkpoint.id, decision="approve", source="mcp"
    )
    assert applied is True
    (grill,) = _grills(h, run_id)

    p.script("triage", _triage("feature"))
    p.script("analizer", _analizer(ANALIZER_SPEC))
    p.script("architect", _architect(SPEC_V1, PLAN_V1))
    _step_until_idle(h)
    p.assert_drained()
    assert _status(h, run_id) == ("awaiting_human", "awaiting_design_model")

    # The worker opened no grill; the interview's one row stands, unchanged.
    assert _grills(h, run_id) == [grill]
    (analizer_call,) = [c for c in p.calls if c.role == "analizer"]
    assert draft.content_text.strip() in analizer_call.prompt

    spawns = _spawns(h, run_id)
    (analizer_spawn,) = [s for s in spawns if s.role == "analizer"]
    assert _artifact(h, run_id, "spec", "spec.md", 1) == draft
    v2 = _artifact(h, run_id, "spec", "spec.md", 2)
    assert v2.created_by_spawn_id == analizer_spawn.id
    assert v2.content_text == ANALIZER_SPEC

    (design,) = [cp for cp in h.store.list_checkpoints(run_id) if cp.kind == "design_model"]
    assert design.artifact_version_id is not None
    assert design.artifact_version_id != draft.id
    bound = h.store.get_artifact_by_id(design.artifact_version_id)
    assert bound is not None and bound.created_by_spawn_id is not None
    assert (bound.kind, bound.name) == ("spec", "spec.md")
    assert _role_phases(h, run_id) == [
        ("conductor", "triage"),
        ("analizer", "analysis"),
        ("architect", "architecture"),
    ]
    _assert_calls_match_spawns(h, run_id)

    # Through spec_plan review, prompts and prompts review to the close. `task.md` is staged
    # only for the spec_plan review, and the packet is gone once the spawn returns, so the
    # reviewer reply reads it while it runs.
    staged_task_md: list[str] = []

    def reviewer_reading_task_md(spec: SpawnSpec) -> str:
        staged_task_md.append((spec.cwd / "task.md").read_text(encoding="utf-8"))
        return _approving_reviewer(spec)

    p.script("review_spec_plan", reviewer_reading_task_md)
    p.script("spellwright", _spellwright(PROMPTS_V1))
    p.script("review_prompts", _approving_reviewer)
    _decide(h, run_id, "design_model", "approve")
    _step_until_idle(h)
    p.assert_drained()

    (task_md,) = staged_task_md
    assert draft.content_text.strip() in task_md
    assert "Which accounts are in scope?" not in task_md
    assert _grills(h, run_id) == [grill]
    assert [cp.kind for cp in h.store.list_checkpoints(run_id)] == ["grill", "design_model"]

    # The draft stays v1, untouched; every other artifact row is a planning version with the
    # spawn that wrote it.
    assert _artifact(h, run_id, "spec", "spec.md", 1) == draft
    artifacts = h.store.list_artifacts(run_id)
    assert [a.id for a in artifacts if a.created_by_spawn_id is None] == [draft.id]
    spawn_ids = {s.id for s in _spawns(h, run_id)}
    assert {a.created_by_spawn_id for a in artifacts if a.id != draft.id} <= spawn_ids
    assert sorted((a.kind, a.name, a.version_no) for a in artifacts) == [
        ("plan", "plan.md", 1),
        ("prompt", "prompts.md", 1),
        ("spec", "spec.md", 1),
        ("spec", "spec.md", 2),
        ("spec", "spec.md", 3),
    ]

    run = h.store.get_run_by_id(run_id)
    assert run is not None
    assert (run.status, run.phase) == ("complete", "planning_complete")
    assert run.closed_at is not None
    assert run.worktree_path is None
    assert _role_phases(h, run_id) == [
        ("conductor", "triage"),
        ("analizer", "analysis"),
        ("architect", "architecture"),
        ("cold_reviewer", "spec_plan_review"),
        ("spellwright", "prompts"),
        ("cold_reviewer", "prompts_review"),
    ]
    _assert_calls_match_spawns(h, run_id)
