"""ExecutionSandbox seam: where local gate commands and runtime spawns execute (FR-12.2, D-19).

`StepWorker` sends every local gate command and every coder and cold-reviewer spawn through one
`ExecutionSandbox`. `LocalSubprocessSandbox` is today's behaviour, unchanged: gates run through
`GitWorktreeManager.run_gate_command` (scrubbed env, process-group kill on timeout) and spawns
call the provider directly. A container sandbox later implements the same two methods.

The wrapping happens on the worker side: `SandboxedRuntimeProvider` is a `RuntimeProvider`, so
`GuaranteedSpawnRunner` and `stager.py` take it unchanged, and `providers/` never imports
`worker/`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from bureau.providers.base import ProviderResult, RuntimeProvider, SpawnSpec
from bureau.worker.git_ops import (
    DEFAULT_GATE_TIMEOUT_SECONDS,
    GateCommandResult,
    GitWorktreeManager,
)


class ExecutionSandbox(Protocol):
    def run_gate(
        self,
        worktree_path: Path,
        command: str,
        *,
        timeout_seconds: float = DEFAULT_GATE_TIMEOUT_SECONDS,
    ) -> GateCommandResult: ...

    def invoke_runtime(self, provider: RuntimeProvider, spec: SpawnSpec) -> ProviderResult: ...


class LocalSubprocessSandbox:
    """Default sandbox: host subprocesses, exactly as the worker ran them before the seam."""

    def __init__(self, git_manager: GitWorktreeManager) -> None:
        self._git = git_manager

    def run_gate(
        self,
        worktree_path: Path,
        command: str,
        *,
        timeout_seconds: float = DEFAULT_GATE_TIMEOUT_SECONDS,
    ) -> GateCommandResult:
        return self._git.run_gate_command(
            worktree_path, command, timeout_seconds=timeout_seconds
        )

    def invoke_runtime(self, provider: RuntimeProvider, spec: SpawnSpec) -> ProviderResult:
        return provider.invoke(spec)


class SandboxedRuntimeProvider:
    """`RuntimeProvider` that routes each `invoke` through an `ExecutionSandbox`."""

    def __init__(self, sandbox: ExecutionSandbox, provider: RuntimeProvider) -> None:
        self._sandbox = sandbox
        self._provider = provider

    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        return self._sandbox.invoke_runtime(self._provider, spec)
