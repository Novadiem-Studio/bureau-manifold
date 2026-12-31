"""The Conductor's token share on a real `execute-plan` run (run-local AC-16, campaign AC-11).

`control_plane` creates and decides; `StepWorker.step_once` drives; every assertion reads back
through the real `Store` on Postgres 17. A scripted provider answers every spawn from per-key
FIFO queues and reports invented per-role usage, so no test reaches a real CLI, a paid API or
the network. The Git origin is a local bare repo.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from bureau.models import SpawnRecord, TokenUsage
from bureau.providers.base import ProviderResult, SpawnSpec
from bureau.repositories.postgres import PostgresStore
from bureau.rules.accounting import (
    CONDUCTOR_ROLE,
    CONDUCTOR_SHARE_LIMIT,
    CONDUCTOR_SHARE_TARGET,
    conductor_share,
)
from bureau.services import control_plane
from bureau.worker.git_ops import GitWorktreeManager
from bureau.worker.github_delivery import LocalBareRepoDeliveryTransport
from bureau.worker.runner import StepWorker
from tests.api.test_mcp_and_e2e_build_review_cold import _init_bare_repo_with_seed_code
from tests.worker.test_planning_producer_unit import _approving_reviewer, _architect, _triage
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
PROMPTS_V1 = "# Prompts\n\n## 01 lines\n\nBuild the line formatter for AC-1.\n"

# D-11: invented per-spawn usage, shaped like recorded envelopes.
USAGE_BY_ROLE: dict[str, TokenUsage] = {
    CONDUCTOR_ROLE: TokenUsage(turns=1, input_tokens=2_000, output_tokens=400),
    "architect": TokenUsage(
        turns=1, input_tokens=8_000, cache_read_tokens=40_000, output_tokens=6_000
    ),
    "spellwright": TokenUsage(
        turns=1, input_tokens=8_000, cache_read_tokens=40_000, output_tokens=6_000
    ),
    "cold_reviewer": TokenUsage(
        turns=1, input_tokens=6_000, cache_read_tokens=30_000, output_tokens=2_000
    ),
}

Reply = str | Callable[[SpawnSpec], str]


@dataclass(frozen=True)
class _Call:
    key: str
    role: str


class _ScriptedUsageProvider:
    """Answers each spawn from the FIFO queue of its key, reports the D-11 usage of its role and
    records every call. Keys: producers by role; the Conductor by its prompt header (`triage` /
    `adjudicate`); the reviewer by which primary is staged. An unscripted spawn raises.

    A copy of the planning e2e provider, not an import, so this regression stands on its own.
    """

    def __init__(self) -> None:
        self._queues: dict[str, list[Reply]] = {}
        self.calls: list[_Call] = []

    def script(self, key: str, *replies: Reply) -> None:
        self._queues.setdefault(key, []).extend(replies)

    def assert_drained(self) -> None:
        assert {k: len(q) for k, q in self._queues.items() if q} == {}

    def _key(self, spec: SpawnSpec) -> str:
        if spec.role == CONDUCTOR_ROLE:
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
        self.calls.append(_Call(key, spec.role))
        queue = self._queues.get(key)
        if not queue:
            raise AssertionError(f"unscripted {key} spawn")
        reply = queue.pop(0)
        text = reply if isinstance(reply, str) else reply(spec)
        return ProviderResult(status="complete", output_text=text, usage=USAGE_BY_ROLE[spec.role])


def _spellwright(prompts_md: str) -> str:
    return json.dumps({"prompts_md": prompts_md})


def _tokens(s: SpawnRecord) -> int:
    return sum(
        v or 0
        for v in (
            s.input_tokens,
            s.cache_create_tokens,
            s.cache_read_tokens,
            s.output_tokens,
            s.advisor_tokens,
        )
    )


def test_execute_plan_conductor_share_below_ten_percent(
    store: PostgresStore, tmp_path: Path
) -> None:
    """One BLOCKED spec_plan verdict adjudicated `fix`, then approvals to the close.

    The count assertion is structural and is the real guard: exactly one Conductor `triage` and
    one `adjudicate` per BLOCKED verdict, so a Conductor spawned per producer spawn or per
    verdict goes red whatever the token sizes. The ratio assertion runs the real totals query
    over rows this run wrote, but its value depends on the invented D-11 fixture sizes
    (4,800 of 280,800 tokens here): it guards against Conductor growth relative to those sizes
    and is not a measurement of real-world share.
    """
    bare_repo = _init_bare_repo_with_seed_code(tmp_path)
    stage_root = tmp_path / "stage"
    stage_root.mkdir()
    provider = _ScriptedUsageProvider()
    worker = StepWorker(
        worker_id="worker-conductor-share",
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

    provider.script("triage", _triage("execute-plan"))
    provider.script("architect", _architect(SPEC_V1, PLAN_V1), _architect(SPEC_V2, PLAN_V2))
    provider.script("review_spec_plan", _blocking("spec-gap-1"), _approving_reviewer)
    provider.script("adjudicate", _routes(("spec-gap-1", "fix", None, ())))
    provider.script("spellwright", _spellwright(PROMPTS_V1))
    provider.script("review_prompts", _approving_reviewer)
    run_id = control_plane.create_run(
        store,
        slug="20261229-ledger-share",
        project_slug=PROJECT,
        title="Atlas ledger export",
        workflow="execute-plan",
        initial_prompt="Export one ledger line per account each night.",
    ).id

    assert worker.step_once() is True
    assert worker.step_once() is False
    (design,) = [
        cp for cp in store.list_checkpoints(run_id, open_only=True) if cp.kind == "design_model"
    ]
    _, applied = control_plane.decide_checkpoint(
        store, checkpoint_id=design.id, decision="approve", source="mcp"
    )
    assert applied is True
    assert worker.step_once() is True
    assert worker.step_once() is False

    spawns = store.list_spawns(run_id)

    # Structural: one triage, one adjudicate for the one BLOCKED verdict.
    conductor_spawns = [s for s in spawns if s.role == CONDUCTOR_ROLE]
    assert len(conductor_spawns) == 2
    assert [c.key for c in provider.calls if c.role == CONDUCTOR_ROLE] == ["triage", "adjudicate"]
    assert [s.phase for s in conductor_spawns] == ["triage", "spec_plan_review"]

    # Fixture-dependent: the share from the real query over this run's rows.
    totals = store.get_run_token_totals(run_id)
    share = conductor_share(totals)
    assert share is not None
    assert share < CONDUCTOR_SHARE_LIMIT
    assert share < CONDUCTOR_SHARE_TARGET

    # The query agrees with the Python sum over the rows `list_spawns` returns.
    assert totals.total_tokens == sum(_tokens(s) for s in spawns)
    assert totals.conductor_tokens == sum(_tokens(s) for s in conductor_spawns)
    assert (totals.conductor_tokens, totals.total_tokens) == (4_800, 280_800)

    provider.assert_drained()
    run = store.get_run_by_id(run_id)
    assert run is not None
    assert (run.status, run.phase) == ("complete", "planning_complete")
    assert sorted(v.decision for v in store.list_verdicts(run_id)) == [
        "APPROVED",
        "APPROVED",
        "BLOCKED",
    ]
