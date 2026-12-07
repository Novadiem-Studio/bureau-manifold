"""ExecutionSandbox seam (FR-12.2, R-11, AC-11), DB-free.

The live half (every gate and spawn of the build-review-cold e2e passing through an injected
sandbox) is in `tests/api/test_mcp_and_e2e_build_review_cold.py`.
"""

from __future__ import annotations

import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest

from bureau.models import Project, ProjectGate, Run, TokenUsage
from bureau.providers.base import (
    GuaranteedSpawnRunner,
    ProviderResult,
    RuntimeProvider,
    SpawnSpec,
)
from bureau.repositories.protocols import Store
from bureau.worker.git_ops import (
    DEFAULT_GATE_TIMEOUT_SECONDS,
    GateCommandResult,
    GitWorktreeManager,
)
from bureau.worker.github_delivery import DeliveryTransport
from bureau.worker.runner import StepWorker
from bureau.worker.sandbox import LocalSubprocessSandbox, SandboxedRuntimeProvider
from tests.worker.test_cold_stager import _InMemorySpawnStore


def _spec(tmp_path: Path, role: str = "coder") -> SpawnSpec:
    return SpawnSpec(
        run_id=1,
        role=role,
        host="claude",
        configured_model="sonnet",
        actual_model="sonnet",
        attempt_no=1,
        prompt="Add multiply(a, b).",
        cwd=tmp_path,
    )


class _FakeProvider:
    def __init__(self) -> None:
        self.seen: list[SpawnSpec] = []

    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        self.seen.append(spec)
        return ProviderResult(
            status="complete", output_text="done", usage=TokenUsage(turns=1, output_tokens=5)
        )


class _RecordingSandbox:
    def __init__(self, inner: LocalSubprocessSandbox) -> None:
        self._inner = inner
        self.roles: list[str] = []
        self.gate_commands: list[str] = []

    def run_gate(
        self,
        worktree_path: Path,
        command: str,
        *,
        timeout_seconds: float = DEFAULT_GATE_TIMEOUT_SECONDS,
    ) -> GateCommandResult:
        self.gate_commands.append(command)
        return self._inner.run_gate(worktree_path, command, timeout_seconds=timeout_seconds)

    def invoke_runtime(self, provider: RuntimeProvider, spec: SpawnSpec) -> ProviderResult:
        self.roles.append(spec.role)
        return self._inner.invoke_runtime(provider, spec)


def _local(tmp_path: Path) -> LocalSubprocessSandbox:
    return LocalSubprocessSandbox(
        GitWorktreeManager(mirrors_root=tmp_path / "mirrors", worktrees_root=tmp_path / "wt")
    )


def test_local_gate_runs_in_the_worktree_and_strips_a_canary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BUREAU_SECRET_CANARY", "canary_40417")
    sandbox = _local(tmp_path)

    ok = sandbox.run_gate(tmp_path, "echo ok")
    assert ok.exit_code == 0
    assert ok.log_text == "ok"

    env_dump = sandbox.run_gate(tmp_path, "env; pwd")
    assert env_dump.exit_code == 0
    assert "canary_40417" not in env_dump.log_text
    assert os.path.realpath(tmp_path) in env_dump.log_text


def test_local_gate_honours_the_timeout(tmp_path: Path) -> None:
    res = _local(tmp_path).run_gate(tmp_path, "sleep 5", timeout_seconds=0.2)
    assert res.exit_code == 124


def test_invoke_runtime_delegates_to_the_provider(tmp_path: Path) -> None:
    provider = _FakeProvider()
    spec = _spec(tmp_path)
    result = _local(tmp_path).invoke_runtime(provider, spec)
    assert result.status == "complete"
    assert provider.seen == [spec]


def test_sandboxed_provider_routes_spawns_through_the_sandbox(tmp_path: Path) -> None:
    provider = _FakeProvider()
    sandbox = _RecordingSandbox(_local(tmp_path))
    store = _InMemorySpawnStore()
    runner = GuaranteedSpawnRunner(store, SandboxedRuntimeProvider(sandbox, provider))

    completed = runner.execute(_spec(tmp_path, "coder"))
    runner.execute(_spec(tmp_path, "cold_reviewer"))

    assert sandbox.roles == ["coder", "cold_reviewer"]
    assert [s.role for s in provider.seen] == ["coder", "cold_reviewer"]
    assert completed.record.status == "complete"
    assert completed.output_text == "done"
    assert [r.status for r in store.spawns.values()] == ["complete", "complete"]
    assert store.spawns[1].output_tokens == 5


class _GateRecordingStore(_InMemorySpawnStore):
    def __init__(self) -> None:
        super().__init__()
        self.gate_runs: list[tuple[str, int]] = []

    def record_gate_run(self, *, gate_name: str, exit_code: int, **kwargs: Any) -> None:
        self.gate_runs.append((gate_name, exit_code))


def _committed_worktree(root: Path) -> tuple[Path, str]:
    wt = root / "wt-atlas"
    wt.mkdir()

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-c", "user.name=Atlas", "-c", "user.email=atlas@example.invalid", *args],
            cwd=wt,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    git("init", "-q")
    (wt / "calc.py").write_text("x = 1\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    (wt / "calc.py").write_text("x = 2\n", encoding="utf-8")
    git("commit", "-qam", "head")
    return wt, base


def _stub_run(worktree: Path, base_sha: str) -> Run:
    now = datetime(2026, 12, 7, tzinfo=UTC)
    return Run(
        id=1,
        slug="20261207-sandbox",
        project_id=1,
        project_slug="atlas-service",
        campaign_id=None,
        title="Bump x",
        workflow="build-review-cold",
        status="running",
        phase="local_gates",
        runtime="claude",
        full_tilt=False,
        worktree_path=str(worktree),
        branch="bureau/sandbox",
        base_sha=base_sha,
        head_sha="0" * 40,
        issue_number=1,
        pr_number=None,
        created_at=now,
        updated_at=now,
        closed_at=None,
    )


def _stub_project(gates: tuple[ProjectGate, ...]) -> Project:
    return Project(
        id=1,
        slug="atlas-service",
        github_repo="acme-org/atlas-service",
        default_base_branch="main",
        allow_third_party_review=False,
        ci_covers_full_suite=True,
        gates=gates,
        stack_tags=(),
        created_at=datetime(2026, 12, 7, tzinfo=UTC),
    )


def _step_worker(
    tmp_path: Path,
    store: _GateRecordingStore,
    sandbox: _RecordingSandbox,
    provider: _FakeProvider,
) -> StepWorker:
    # Safe casts: these paths only call record_gate_run / start_spawn / finish_spawn on the store,
    # and never reach delivery; anything else fails loudly with AttributeError.
    return StepWorker(
        worker_id="worker-sandbox",
        store=cast(Store, store),
        provider=provider,
        git_manager=GitWorktreeManager(
            mirrors_root=tmp_path / "mirrors", worktrees_root=tmp_path / "wt"
        ),
        delivery=cast(DeliveryTransport, object()),
        lease_seconds=0,
        sandbox=sandbox,
    )


@pytest.mark.parametrize(
    ("gates", "expected"),
    [
        ((), ["git diff --check"]),
        (
            (ProjectGate("unit", "echo unit"), ProjectGate("lint", "exit 3")),
            ["echo unit", "exit 3"],
        ),
    ],
)
def test_step_worker_runs_every_local_gate_through_the_sandbox(
    gates: tuple[ProjectGate, ...], expected: list[str], tmp_path: Path
) -> None:
    worktree, base = _committed_worktree(tmp_path)
    store = _GateRecordingStore()
    sandbox = _RecordingSandbox(_local(tmp_path))
    worker = _step_worker(tmp_path, store, sandbox, _FakeProvider())

    ok, _summary = worker._run_local_gates(_stub_run(worktree, base), _stub_project(gates))

    assert sandbox.gate_commands == expected
    assert ok is (gates == ())
    assert [code for _name, code in store.gate_runs] == ([0] if gates == () else [0, 3])


def test_step_worker_spawns_go_through_the_sandbox(tmp_path: Path) -> None:
    store = _GateRecordingStore()
    sandbox = _RecordingSandbox(_local(tmp_path))
    provider = _FakeProvider()
    worker = _step_worker(tmp_path, store, sandbox, provider)

    worker._spawn_runner.execute(_spec(tmp_path, "mage"))

    assert sandbox.roles == ["mage"]
    assert [s.role for s in provider.seen] == ["mage"]
