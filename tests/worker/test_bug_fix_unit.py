"""`BugFixDriver` repro stage against a stub store, git, sandbox and host (run-local AC-9).

No database and no real CLI. The Analizer goes through the real `GuaranteedSpawnRunner`, backed
by a scripted provider that fails the test on any other role or an unexpected spawn. The repro
command runs only through the stub sandbox; the stub git answers only the clean and HEAD checks,
so any other git call fails the test.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest

from bureau.exceptions import BureauError, InvalidRequestError
from bureau.models import (
    ArtifactKind,
    ArtifactVersion,
    Checkpoint,
    CheckpointKind,
    CheckpointOption,
    GateRun,
    Project,
    RolePolicyConfig,
    RoutingPolicySnapshot,
    Run,
    RunStatus,
    SpawnRecord,
    SpawnStatus,
    SurfaceCode,
    TokenUsage,
)
from bureau.providers.base import GuaranteedSpawnRunner, ProviderResult, SpawnSpec
from bureau.repositories.protocols import Store
from bureau.rules.bug_fix import REPRO_JSON_SCHEMA, ReproSpec, parse_repro_md
from bureau.worker.git_ops import GateCommandResult, GitWorktreeManager
from bureau.worker.runner import LeaseLostError
from bureau.worker.sandbox import ExecutionSandbox
from bureau.worker.workflows.bug_fix import (
    ANALIZER_LEFT_TREE,
    FIX_STAGE_PENDING,
    REPRO_LEFT_TREE,
    UNKNOWN_PHASE,
    BugFixDriver,
)
from bureau.worker.workflows.build_steps import BuildHost
from bureau.worker.workflows.planning import Heartbeat

NOW = datetime(2026, 12, 29, tzinfo=UTC)
BASE = "b" * 40
MOVED = "e" * 40
WORKTREE = "/nonexistent/worktree"
CMD = "uv run pytest tests/test_atlas_reports.py::test_summary_totals -x"
EXPECTED = "AssertionError: assert 41 == 42"
RED_LOG = "E   AssertionError: assert 41 == 42\n1 failed in 0.12s\n"
MISSING_FILE_LOG = "ERROR: file or directory not found: tests/test_atlas_new.py\n\nno tests ran\n"
PROJECT = Project(
    id=1,
    slug="atlas-service",
    github_repo="acme-org/atlas-service",
    default_base_branch="main",
    allow_third_party_review=False,
    ci_covers_full_suite=False,
    gates=(),
    stack_tags=(),
    created_at=NOW,
)


def _run(phase: str, **overrides: Any) -> Run:
    base = Run(
        id=9,
        slug="20261229-bugfix",
        project_id=1,
        project_slug="atlas-service",
        campaign_id=None,
        title="Fix report totals",
        workflow="bug-fix",
        status="queued" if phase == "queued" else "running",
        phase=phase,
        runtime="claude",
        full_tilt=False,
        worktree_path=None,
        branch=None,
        base_sha=None,
        head_sha=None,
        issue_number=None,
        pr_number=None,
        created_at=NOW,
        updated_at=NOW,
        closed_at=None,
    )
    return replace(base, **overrides)


def _started(phase: str) -> Run:
    """A run past `setup_delivery`: worktree and starting HEAD recorded."""
    return _run(
        phase,
        worktree_path=WORKTREE,
        branch="fix/5-20261229-bugfix",
        base_sha=BASE,
        head_sha=BASE,
        issue_number=5,
        pr_number=6,
    )


def _reply(command: str = CMD) -> str:
    return json.dumps({"command": command, "expected_failure": EXPECTED, "notes": ""})


class _StubGit:
    """Only the clean-and-HEAD checks; any other git call raises AttributeError."""

    def __init__(self) -> None:
        self.head = BASE
        self.clean = True
        self.checks = 0

    def is_worktree_clean(self, worktree_path: Path) -> bool:
        assert worktree_path == Path(WORKTREE)
        self.checks += 1
        return self.clean

    def read_head_sha(self, worktree_path: Path) -> str:
        assert worktree_path == Path(WORKTREE)
        return self.head


class _StubSandbox:
    """Scripted repro results; each run pops one. `on_run` lets a command dirty the tree."""

    def __init__(self, git: _StubGit) -> None:
        self.git = git
        self.results: list[tuple[int, str]] = []
        self.calls: list[tuple[Path, str, str]] = []
        self.on_run: Callable[[], None] | None = None

    def run_gate(
        self, worktree_path: Path, command: str, *, timeout_seconds: float = 900.0
    ) -> GateCommandResult:
        assert self.results, "no repro run was expected here"
        self.calls.append((worktree_path, command, self.git.head))
        if self.on_run is not None:
            self.on_run()
        exit_code, log_text = self.results.pop(0)
        return GateCommandResult(exit_code=exit_code, duration_ms=25, log_text=log_text)

    def invoke_runtime(self, provider: Any, spec: SpawnSpec) -> ProviderResult:
        raise AssertionError("the repro stage never invokes a runtime through the sandbox")


class _StubStore:
    """The Store methods the driver reaches; anything else fails with AttributeError."""

    def __init__(self, run: Run) -> None:
        self.run = run
        self.spawns: list[SpawnRecord] = []
        self.artifacts: list[ArtifactVersion] = []
        self.gate_runs: list[GateRun] = []
        self.checkpoints: list[Checkpoint] = []
        self.phases: list[str] = []

    def update_run_state(self, run_id: int, **kw: Any) -> Run:
        assert run_id == self.run.id
        if kw.get("phase") is not None:
            self.phases.append(kw["phase"])
        changes = {
            k: v
            for k, v in kw.items()
            if v is not None and k not in ("clear_worktree_path", "closed")
        }
        self.run = replace(self.run, **changes)
        return self.run

    def get_routing_snapshot(self) -> RoutingPolicySnapshot:
        return RoutingPolicySnapshot(
            tier_models={("claude", "strong"): "model-alpha-7"},
            roles={
                "analizer": RolePolicyConfig(
                    role_key="analizer",
                    default_tier="strong",
                    fresh_context_required=False,
                    floor_tier="standard",
                )
            },
            escalation_rungs={},
        )

    def start_spawn(self, **kw: Any) -> SpawnRecord:
        rec = SpawnRecord(
            id=len(self.spawns) + 1,
            run_id=kw["run_id"],
            role=kw["role"],
            host=kw["host"],
            configured_model=kw["configured_model"],
            actual_model=kw["actual_model"],
            override_reason=kw.get("override_reason"),
            attempt_no=kw["attempt_no"],
            is_rework=kw.get("is_rework", False),
            status="started",
            turns=None,
            input_tokens=None,
            cache_create_tokens=None,
            cache_read_tokens=None,
            output_tokens=None,
            advisor_tokens=None,
            started_at=NOW,
            ended_at=None,
            phase=kw.get("phase"),
        )
        self.spawns.append(rec)
        return rec

    def finish_spawn(
        self,
        spawn_id: int,
        *,
        status: SpawnStatus,
        usage: TokenUsage | None = None,
        actual_model: str | None = None,
    ) -> SpawnRecord:
        idx = spawn_id - 1
        self.spawns[idx] = replace(self.spawns[idx], status=status, ended_at=NOW)
        return self.spawns[idx]

    def list_spawns(self, run_id: int) -> list[SpawnRecord]:
        return list(self.spawns)

    def save_artifact(
        self,
        *,
        run_id: int,
        kind: ArtifactKind,
        name: str,
        content_text: str,
        git_base_sha: str | None = None,
        git_head_sha: str | None = None,
        created_by_spawn_id: int | None = None,
    ) -> ArtifactVersion:
        art = ArtifactVersion(
            id=500 + len(self.artifacts),
            run_id=run_id,
            kind=kind,
            name=name,
            version_no=1 + sum(1 for a in self.artifacts if a.name == name),
            sha256="0" * 64,
            content_text=content_text,
            git_base_sha=git_base_sha,
            git_head_sha=git_head_sha,
            created_by_spawn_id=created_by_spawn_id,
            created_at=NOW,
        )
        self.artifacts.append(art)
        return art

    def record_gate_run(
        self,
        *,
        run_id: int,
        mode: str,
        head_sha: str,
        gate_name: str,
        exit_code: int,
        duration_ms: int,
        log_text: str,
        surfaces: Sequence[SurfaceCode] = (),
        checkpoint_id: int | None = None,
    ) -> GateRun:
        assert mode == "local"
        gate = GateRun(
            id=len(self.gate_runs) + 1,
            run_id=run_id,
            checkpoint_id=checkpoint_id,
            mode="local",
            head_sha=head_sha,
            gate_name=gate_name,
            exit_code=exit_code,
            duration_ms=duration_ms,
            log_text=log_text,
            surfaces=tuple(surfaces),
            created_at=NOW,
        )
        self.gate_runs.append(gate)
        return gate

    def list_gate_runs(self, run_id: int, *, head_sha: str | None = None) -> list[GateRun]:
        return [g for g in self.gate_runs if head_sha is None or g.head_sha == head_sha]

    def create_checkpoint(
        self,
        *,
        run_id: int,
        kind: CheckpointKind,
        question: str,
        options: Sequence[CheckpointOption] = (),
        signals: Sequence[int] = (),
        artifact_version_id: int | None = None,
    ) -> Checkpoint:
        cp = Checkpoint(
            id=100 + len(self.checkpoints),
            run_id=run_id,
            seq_no=len(self.checkpoints) + 1,
            kind=kind,
            status="open",
            artifact_version_id=artifact_version_id,
            question=question,
            options=tuple(options),
            signals=tuple(signals),
            decision_text=None,
            decided_source=None,
            raised_at=NOW,
            resolved_at=None,
        )
        self.checkpoints.append(cp)
        return cp

    def resolve_latest(self, decision: str) -> None:
        self.checkpoints[-1] = replace(
            self.checkpoints[-1], status="resolved", decision_text=decision, resolved_at=NOW
        )

    def seed_spawn(self, role: str, phase: str) -> None:
        rec = self.start_spawn(
            run_id=self.run.id,
            role=role,
            host="claude",
            configured_model="model-alpha-7",
            actual_model="model-alpha-7",
            attempt_no=1,
            phase=phase,
        )
        self.finish_spawn(rec.id, status="complete")


class _StubHost:
    """`BuildHost` over the stub store. Setup and the fork steps mirror `StepWorker`'s; every
    coder, gate, review and merge step fails the test (zero `mage` spawns before a red repro)."""

    def __init__(self, store: _StubStore) -> None:
        self.store = store
        self.setup_calls = 0
        self.park_phases: list[str] = []

    def setup_delivery(self, run: Run, project: Project) -> Run:
        self.setup_calls += 1
        return self.store.update_run_state(
            run.id,
            status="running",
            phase="coding",
            worktree_path=WORKTREE,
            branch="fix/5-20261229-bugfix",
            base_sha=BASE,
            head_sha=BASE,
            issue_number=5,
            pr_number=6,
        )

    def handle_adjudication_decision(
        self, run: Run, project: Project, *, park_phase: str = "awaiting_adjudication"
    ) -> tuple[bool, str]:
        self.park_phases.append(park_phase)
        latest = [cp for cp in self.store.checkpoints if cp.kind == "genuine_fork"][-1]
        if latest.status == "open":
            self.store.update_run_state(run.id, status="awaiting_human", phase=park_phase)
            return False, ""
        if latest.decision_text == "cancel":
            self.store.update_run_state(run.id, status="cancelled", phase="cancelled")
            return False, ""
        return True, "ADJUDICATION-FEEDBACK"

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
        cp = self.store.create_checkpoint(
            run_id=run.id,
            kind=kind,
            question=question,
            options=options,
            signals=signals,
            artifact_version_id=artifact_version_id,
        )
        self.store.update_run_state(run.id, status=status, phase=phase)
        return cp

    def latest_task_brief(self, run_id: int) -> str:
        return "Report totals are off by one."

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"the repro stage must not reach host.{name}")


class _Analizer:
    """Scripted Analizer: each spawn pops one reply; any other role or extra spawn fails."""

    def __init__(self, replies: Sequence[str] = ()) -> None:
        self.replies = list(replies)
        self.specs: list[SpawnSpec] = []
        self.on_invoke: Callable[[], None] | None = None

    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        assert spec.role == "analizer", f"unexpected spawn {spec.role}"
        assert self.replies, "no Analizer spawn was expected here"
        self.specs.append(spec)
        if self.on_invoke is not None:
            self.on_invoke()
        return ProviderResult(
            status="complete", output_text=self.replies.pop(0), usage=TokenUsage(turns=1)
        )


class _Heartbeat:
    def assert_active(self) -> None:
        return None


class _H:
    def __init__(self, tmp_path: Path, run: Run) -> None:
        self.git = _StubGit()
        self.store = _StubStore(run)
        self.host = _StubHost(self.store)
        self.sandbox = _StubSandbox(self.git)
        self.analizer = _Analizer()
        stage_root = tmp_path / "stage"
        stage_root.mkdir()
        store = cast(Store, self.store)
        self.driver = BugFixDriver(
            store,
            GuaranteedSpawnRunner(store, self.analizer),
            cast(GitWorktreeManager, self.git),
            cast(ExecutionSandbox, self.sandbox),
            stage_root,
            cast(BuildHost, self.host),
        )

    def script(self, *rounds: tuple[int, str] | str) -> None:
        """Each round is a repro result `(exit, log)` after a valid reply, or a raw reply that
        is malformed (no repro run follows it)."""
        for r in rounds:
            if isinstance(r, str):
                self.analizer.replies.append(r)
            else:
                self.analizer.replies.append(_reply())
                self.sandbox.results.append(r)

    def drive(self, heartbeat: Heartbeat | None = None) -> None:
        self.driver.drive(self.store.run, PROJECT, heartbeat or _Heartbeat())

    def drive_to_pending(self) -> None:
        with pytest.raises(InvalidRequestError, match=FIX_STAGE_PENDING):
            self.drive()

    def roles(self) -> list[str]:
        return [s.role for s in self.store.spawns]


def _done(h: _H) -> None:
    """Every scripted reply and repro result was used, and no coder ever ran."""
    assert h.analizer.replies == [] and h.sandbox.results == []
    assert "mage" not in h.roles()


# --- construction and phase guards ------------------------------------------------------------


class _Untouchable:
    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"constructor touched {name}")


def test_constructor_makes_no_store_or_git_call(tmp_path: Path) -> None:
    nothing = cast(Any, _Untouchable())
    BugFixDriver(nothing, nothing, nothing, nothing, tmp_path, nothing)


@pytest.mark.parametrize(
    "phase", ["local_gates", "cold_review", "awaiting_adjudication", "triage", "complete"]
)
def test_unknown_phase_refuses_without_spawn(tmp_path: Path, phase: str) -> None:
    h = _H(tmp_path, _started(phase))
    with pytest.raises(InvalidRequestError, match=UNKNOWN_PHASE):
        h.drive()
    assert h.store.spawns == [] and h.store.phases == [] and h.host.setup_calls == 0


def test_coding_refuses_until_the_fix_stage_lands(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("coding"))
    h.drive_to_pending()
    assert h.store.spawns == [] and h.store.phases == [] and h.sandbox.calls == []


# --- red path ---------------------------------------------------------------------------------


def test_queued_reaches_a_red_repro_then_coding(tmp_path: Path) -> None:
    h = _H(tmp_path, _run("queued"))
    h.script((1, RED_LOG))
    h.drive_to_pending()

    assert h.host.setup_calls == 1
    assert h.store.phases == ["coding", "repro", "coding"]
    [spec] = h.analizer.specs
    assert (spec.role, spec.read_only, spec.isolated, spec.phase) == (
        "analizer",
        True,
        False,
        "repro",
    )
    assert spec.json_schema == REPRO_JSON_SCHEMA
    assert spec.cwd == Path(WORKTREE)
    assert (spec.configured_model, spec.actual_model) == ("model-alpha-7", "model-alpha-7")
    assert (spec.attempt_no, spec.is_rework) == (1, False)
    assert "Report totals are off by one." in spec.prompt
    assert "None: this is the first round." in spec.prompt

    [art] = h.store.artifacts
    assert (art.kind, art.name, art.created_by_spawn_id) == ("repro", "repro.md", 1)
    assert parse_repro_md(art.content_text) == ReproSpec(
        command=CMD, expected_failure=EXPECTED, notes=""
    )
    # The command runs only through the sandbox, in the worktree, at the starting HEAD.
    assert h.sandbox.calls == [(Path(WORKTREE), CMD, BASE)]
    [gate] = h.store.gate_runs
    assert (gate.gate_name, gate.head_sha, gate.exit_code, gate.log_text) == (
        "repro",
        BASE,
        1,
        RED_LOG,
    )
    assert h.store.run.phase == "coding" and h.store.checkpoints == []
    _done(h)


def test_resume_in_repro_skips_delivery(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("repro"))
    h.script((1, RED_LOG))
    h.drive_to_pending()
    assert h.host.setup_calls == 0
    assert h.store.phases == ["coding"]
    _done(h)


# --- bounces ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("exit_code", "reason"),
    [(0, "passed"), (124, "timed out"), (127, "command could not run")],
)
def test_not_red_exit_bounces_the_analizer(tmp_path: Path, exit_code: int, reason: str) -> None:
    log = "HEAD-OF-LOG " + "x" * 600 + " TAIL-OF-LOG"
    h = _H(tmp_path, _started("repro"))
    h.script((exit_code, log), (1, RED_LOG))
    h.drive_to_pending()

    first, second = h.analizer.specs
    assert (second.attempt_no, second.is_rework) == (2, True)
    assert f"{reason} (exit {exit_code})" in second.prompt
    assert log[-500:] in second.prompt
    assert "HEAD-OF-LOG" not in second.prompt
    assert [g.exit_code for g in h.store.gate_runs] == [exit_code, 1]
    assert h.store.run.phase == "coding"
    _done(h)


def test_missing_test_file_bounces_not_red(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("repro"))
    h.analizer.replies = [_reply("uv run pytest tests/test_atlas_new.py"), _reply()]
    h.sandbox.results = [(4, MISSING_FILE_LOG), (1, RED_LOG)]
    h.drive_to_pending()

    second = h.analizer.specs[1]
    assert "collection, usage or import error (exit 4)" in second.prompt
    assert [g.exit_code for g in h.store.gate_runs] == [4, 1]
    _done(h)


def test_malformed_reply_gets_the_same_bounded_rework(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("repro"))
    h.script("not json at all", (1, RED_LOG))
    h.drive_to_pending()

    second = h.analizer.specs[1]
    assert "analizer reply is not valid JSON" in second.prompt
    assert "not json at all" not in second.prompt
    # The malformed reply saved nothing and ran nothing.
    assert len(h.store.artifacts) == 1 and len(h.sandbox.calls) == 1
    _done(h)


def test_exhaustion_parks_at_the_repro_fork_and_stays_while_open(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("repro"))
    h.script((0, "1 passed"), "not json", (124, "timeout"))
    h.drive()

    assert h.roles() == ["analizer"] * 3
    [cp] = h.store.checkpoints
    assert cp.kind == "genuine_fork" and cp.status == "open"
    assert [o.option_key for o in cp.options] == ["retry", "cancel"]
    assert "3 Analizer attempt(s)" in cp.question and "timed out" in cp.question
    assert (h.store.run.status, h.store.run.phase) == (
        "awaiting_human",
        "awaiting_repro_adjudication",
    )
    _done(h)

    h.drive()  # still open: re-park, no spawn
    assert h.host.park_phases == ["awaiting_repro_adjudication"]
    assert h.store.run.phase == "awaiting_repro_adjudication"
    assert len(h.store.spawns) == 3 and len(h.store.checkpoints) == 1


def test_retry_resumes_at_repro_with_a_fresh_budget(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("repro"))
    h.script((0, "1 passed"), (0, "1 passed"), (127, "sh: 1: uvx: not found"))
    h.drive()
    h.store.resolve_latest("retry")

    # Fresh budget: 3 prior + 1 + 2 = 6 spawns before the next fork.
    h.script((0, "1 passed"), (0, "1 passed"), (0, "1 passed"))
    h.drive()
    assert h.host.park_phases == ["awaiting_repro_adjudication"]
    assert h.roles() == ["analizer"] * 6
    retry_spec = h.analizer.specs[3]
    # Rebuilt from the latest repro gate run, never the handler's coder feedback.
    assert "command could not run (exit 127)" in retry_spec.prompt
    assert "sh: 1: uvx: not found" in retry_spec.prompt
    assert "ADJUDICATION-FEEDBACK" not in retry_spec.prompt
    assert (retry_spec.attempt_no, retry_spec.is_rework) == (4, True)
    assert len(h.store.checkpoints) == 2
    assert h.store.run.phase == "awaiting_repro_adjudication"
    _done(h)


def test_retry_then_red_reaches_coding(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("repro"))
    h.script((0, "1 passed"), (0, "1 passed"), (0, "1 passed"))
    h.drive()
    h.store.resolve_latest("retry")
    h.script((1, RED_LOG))
    h.drive_to_pending()
    assert h.store.phases[-2:] == ["repro", "coding"]
    _done(h)


def test_cancel_closes_without_a_spawn(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("repro"))
    h.script((0, "1 passed"), (0, "1 passed"), (0, "1 passed"))
    h.drive()
    h.store.resolve_latest("cancel")
    h.drive()
    assert h.store.run.phase == "cancelled" and len(h.store.spawns) == 3


# --- worktree checks --------------------------------------------------------------------------


@pytest.mark.parametrize("change", ["dirty", "moved"])
def test_analizer_that_touches_the_worktree_fails_the_run(tmp_path: Path, change: str) -> None:
    h = _H(tmp_path, _started("repro"))
    h.analizer.replies = [_reply()]

    def touch() -> None:
        if change == "dirty":
            h.git.clean = False
        else:
            h.git.head = MOVED

    h.analizer.on_invoke = touch
    with pytest.raises(BureauError, match=ANALIZER_LEFT_TREE):
        h.drive()
    assert h.store.artifacts == [] and h.sandbox.calls == [] and h.store.gate_runs == []
    assert h.store.run.phase == "repro"


def test_analizer_that_dirties_the_tree_fails_even_on_a_malformed_reply(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("repro"))
    h.analizer.replies = ["not json"]
    h.analizer.on_invoke = lambda: setattr(h.git, "clean", False)
    with pytest.raises(BureauError, match=ANALIZER_LEFT_TREE):
        h.drive()
    assert len(h.store.spawns) == 1


@pytest.mark.parametrize("change", ["dirty", "moved"])
@pytest.mark.parametrize(("exit_code", "log"), [(1, RED_LOG), (0, "1 passed")])
def test_repro_run_that_touches_the_worktree_fails_the_run(
    tmp_path: Path, change: str, exit_code: int, log: str
) -> None:
    h = _H(tmp_path, _started("repro"))
    h.script((exit_code, log))

    def touch() -> None:
        if change == "dirty":
            h.git.clean = False
        else:
            h.git.head = MOVED

    h.sandbox.on_run = touch
    with pytest.raises(BureauError, match=REPRO_LEFT_TREE):
        h.drive()
    # The evidence is recorded at the starting HEAD; the run never reaches `coding`.
    [gate] = h.store.gate_runs
    assert gate.head_sha == BASE
    assert h.store.run.phase == "repro" and "coding" not in h.store.phases
    assert len(h.store.spawns) == 1


# --- lease ------------------------------------------------------------------------------------


class _DyingHeartbeat:
    """Passes its first `alive_calls` checks, then raises like a lost lease."""

    def __init__(self, alive_calls: int) -> None:
        self.alive_calls = alive_calls
        self.calls = 0

    def assert_active(self) -> None:
        self.calls += 1
        if self.calls > self.alive_calls:
            raise LeaseLostError("worker test-worker lost lease on job 1")


@pytest.mark.parametrize(
    ("alive_calls", "setups", "spawns", "artifacts", "repro_runs", "gate_runs", "phases"),
    [
        (0, 0, 0, 0, 0, 0, []),  # before delivery
        (1, 1, 0, 0, 0, 0, ["coding"]),  # delivery outlasted the lease: no `repro` write
        (2, 1, 0, 0, 0, 0, ["coding", "repro"]),  # before the spawn
        (3, 1, 1, 0, 0, 0, ["coding", "repro"]),  # during the spawn: nothing saved
        (4, 1, 1, 0, 0, 0, ["coding", "repro"]),  # before the artifact
        (5, 1, 1, 1, 1, 0, ["coding", "repro"]),  # during the repro run: no gate run
        (6, 1, 1, 1, 1, 1, ["coding", "repro"]),  # before the `coding` write
    ],
)
def test_lost_lease_stops_before_the_next_write(
    tmp_path: Path,
    alive_calls: int,
    setups: int,
    spawns: int,
    artifacts: int,
    repro_runs: int,
    gate_runs: int,
    phases: list[str],
) -> None:
    h = _H(tmp_path, _run("queued"))
    h.script((1, RED_LOG))
    with pytest.raises(LeaseLostError):
        h.drive(_DyingHeartbeat(alive_calls))
    assert h.host.setup_calls == setups
    assert len(h.store.spawns) == spawns
    assert len(h.store.artifacts) == artifacts
    assert len(h.sandbox.calls) == repro_runs
    assert len(h.store.gate_runs) == gate_runs
    assert h.store.phases == phases


def test_lost_lease_before_the_fork_opens_no_checkpoint(tmp_path: Path) -> None:
    h = _H(tmp_path, _started("repro"))
    h.script((0, "1 passed"), (0, "1 passed"), (0, "1 passed"))
    store = h.store

    class _DiesAtFork:
        def assert_active(self) -> None:
            if len(store.gate_runs) == 3:
                raise LeaseLostError("worker test-worker lost lease on job 1")

    with pytest.raises(LeaseLostError):
        h.drive(_DiesAtFork())
    assert len(h.store.gate_runs) == 3 and h.store.checkpoints == []
    assert h.store.run.phase == "repro"


@pytest.mark.parametrize(("alive_calls", "handler_calls"), [(0, 0), (1, 1)])
def test_lost_lease_at_the_repro_fork_writes_nothing(
    tmp_path: Path, alive_calls: int, handler_calls: int
) -> None:
    """Lost before the adjudication handler: the handler never runs. Lost after it: no
    `repro` phase is written and nothing spawns."""
    h = _H(tmp_path, _started("repro"))
    h.script((0, "1 passed"), (0, "1 passed"), (0, "1 passed"))
    h.drive()
    h.store.resolve_latest("retry")
    phases_before = list(h.store.phases)
    with pytest.raises(LeaseLostError):
        h.drive(_DyingHeartbeat(alive_calls))
    assert len(h.host.park_phases) == handler_calls
    assert h.store.phases == phases_before and len(h.store.spawns) == 3
