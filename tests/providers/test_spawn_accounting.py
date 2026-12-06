"""Guaranteed spawn accounting tests against Postgres 17 + subprocess process-group cleanup (AC-4).

Proves that normal completion, provider failure, timeout, and `BaseException` / signal interruption
all close their `bureau.spawns` row with zero surviving `started` rows.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from bureau.models import TokenUsage
from bureau.providers.base import GuaranteedSpawnRunner, ProviderResult, SpawnSpec
from bureau.providers.claude_cli import ClaudeCliProvider
from bureau.repositories.postgres import PostgresStore

pytestmark = pytest.mark.postgres


class _SignalInterrupt(BaseException):
    """Simulates a SIGTERM signal handler raising BaseException mid-spawn."""


def test_every_exit_path_closes_spawn_row_with_zero_surviving_started_spawns(
    store: PostgresStore,
    tmp_path: Path,
) -> None:
    project = store.upsert_project(slug="cobalt-svc", github_repo="acme-org/cobalt-svc")
    run = store.create_run(
        slug="20261206-spawn-accounting",
        project_id=project.id,
        title="Verify AC-4 spawn accounting",
        workflow="build-review-cold",
    )

    def make_spec(attempt: int) -> SpawnSpec:
        return SpawnSpec(
            run_id=run.id,
            role="mage",
            host="claude",
            configured_model="sonnet",
            actual_model="sonnet",
            attempt_no=attempt,
            prompt="Run step",
            cwd=tmp_path,
        )

    # 1. Normal completion with exact token counts
    class _OkProvider:
        def invoke(self, spec: SpawnSpec) -> ProviderResult:
            _ = spec
            return ProviderResult(
                status="complete",
                output_text="done",
                usage=TokenUsage(
                    turns=3,
                    input_tokens=1500,
                    cache_create_tokens=400,
                    cache_read_tokens=900,
                    output_tokens=320,
                    advisor_tokens=50,
                ),
            )

    res_ok = GuaranteedSpawnRunner(store, _OkProvider()).execute(make_spec(1))
    assert res_ok.record.status == "complete"
    assert res_ok.record.input_tokens == 1500
    assert res_ok.record.cache_read_tokens == 900
    assert res_ok.record.output_tokens == 320
    assert res_ok.record.advisor_tokens == 50
    assert res_ok.record.ended_at is not None

    # 2. Uncaught RuntimeError -> status='failed'
    class _CrashProvider:
        def invoke(self, spec: SpawnSpec) -> ProviderResult:
            _ = spec
            raise RuntimeError("subprocess pipe broke")

    with pytest.raises(RuntimeError, match="pipe broke"):
        GuaranteedSpawnRunner(store, _CrashProvider()).execute(make_spec(2))

    # 3. TimeoutError -> status='timed_out'
    class _TimeoutProvider:
        def invoke(self, spec: SpawnSpec) -> ProviderResult:
            _ = spec
            raise TimeoutError("deadline exceeded")

    with pytest.raises(TimeoutError):
        GuaranteedSpawnRunner(store, _TimeoutProvider()).execute(make_spec(3))

    # 4. Signal / BaseException interruption -> status='terminated'
    class _SigtermProvider:
        def invoke(self, spec: SpawnSpec) -> ProviderResult:
            _ = spec
            raise _SignalInterrupt("SIGTERM")

    with pytest.raises(_SignalInterrupt):
        GuaranteedSpawnRunner(store, _SigtermProvider()).execute(make_spec(4))

    # 5. Real subprocess timeout via ClaudeCliProvider process-group kill
    fake_cli = tmp_path / "fake_claude.py"
    fake_cli.write_text(
        f"#!{sys.executable}\nimport time\ntime.sleep(30)\n",
        encoding="utf-8",
    )
    fake_cli.chmod(0o755)
    cli_provider = ClaudeCliProvider(claude_bin=str(fake_cli))
    slow_spec = SpawnSpec(
        run_id=run.id,
        role="mage",
        host="claude",
        configured_model="sonnet",
        actual_model="sonnet",
        attempt_no=5,
        prompt="hang",
        cwd=tmp_path,
        timeout_seconds=0.3,
    )
    res_slow = GuaranteedSpawnRunner(store, cli_provider).execute(slow_spec)
    assert res_slow.record.status == "timed_out"

    all_spawns = store.list_spawns(run.id)
    assert [s.status for s in all_spawns] == [
        "complete",
        "failed",
        "timed_out",
        "terminated",
        "timed_out",
    ]
    assert all(s.ended_at is not None for s in all_spawns)
    assert [s for s in all_spawns if s.status == "started"] == []
