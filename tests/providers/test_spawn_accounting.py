"""Guaranteed spawn accounting tests against Postgres 17 + real OS SIGTERM delivery (AC-4).

Proves that normal completion, provider failure, timeout, and a real OS `SIGTERM` delivered to a
running worker subprocess close their `bureau.spawns` row AND terminate child process groups with
zero surviving `started` rows.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from bureau.models import TokenUsage
from bureau.providers.base import GuaranteedSpawnRunner, ProviderResult, SpawnSpec
from bureau.providers.claude_cli import ClaudeCliProvider
from bureau.repositories.postgres import PostgresStore

pytestmark = pytest.mark.postgres


def test_every_exit_path_and_real_sigterm_closes_spawn_row_with_zero_started_spawns(
    migrated_db_urls: dict[str, str],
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

    # 4. Real subprocess timeout via ClaudeCliProvider process-group kill
    fake_cli = tmp_path / "fake_claude.py"
    child_pid_file = tmp_path / "child.pid"
    fake_cli.write_text(
        f"#!{sys.executable}\n"
        "import os, pathlib, time\n"
        f"pathlib.Path({str(child_pid_file)!r}).write_text(str(os.getpid()))\n"
        "time.sleep(60)\n",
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
        attempt_no=4,
        prompt="hang",
        cwd=tmp_path,
        timeout_seconds=0.3,
    )
    res_slow = GuaranteedSpawnRunner(store, cli_provider).execute(slow_spec)
    assert res_slow.record.status == "timed_out"
    child_pid_file.unlink(missing_ok=True)

    # 5. REAL OS SIGTERM delivered to an external worker Python process mid-spawn!
    worker_script = tmp_path / "run_worker_spawn.py"
    src_root = Path(__file__).resolve().parents[2] / "src"
    worker_script.write_text(
        "import pathlib, sys\n"
        f"sys.path.insert(0, {str(src_root)!r})\n"
        "from bureau.providers.base import GuaranteedSpawnRunner, SpawnSpec\n"
        "from bureau.providers.claude_cli import ClaudeCliProvider\n"
        "from bureau.repositories.postgres import PostgresStore\n"
        f"store = PostgresStore({migrated_db_urls['service']!r}, min_size=1, max_size=2)\n"
        f"provider = ClaudeCliProvider(claude_bin={str(fake_cli)!r})\n"
        "try:\n"
        "    GuaranteedSpawnRunner(store, provider).execute(\n"
        "        SpawnSpec(\n"
        f"            run_id={run.id},\n"
        "            role='mage',\n"
        "            host='claude',\n"
        "            configured_model='sonnet',\n"
        "            actual_model='sonnet',\n"
        "            attempt_no=5,\n"
        "            prompt='wait for sigterm',\n"
        f"            cwd=pathlib.Path({str(tmp_path)!r}),\n"
        "            timeout_seconds=60.0,\n"
        "        )\n"
        "    )\n"
        "finally:\n"
        "    store.close()\n",
        encoding="utf-8",
    )

    worker_proc = subprocess.Popen(
        [sys.executable, str(worker_script)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        spawns_now = store.list_spawns(run.id)
        if len(spawns_now) == 5 and spawns_now[-1].status == "started" and child_pid_file.exists():
            break
        time.sleep(0.05)
    else:
        worker_proc.kill()
        pytest.fail("worker subprocess never entered active started spawn before deadline")

    grandchild_pid = int(child_pid_file.read_text(encoding="utf-8").strip())
    os.kill(worker_proc.pid, signal.SIGTERM)
    worker_proc.wait(timeout=5.0)

    # Grandchild fake_claude process group must also be dead (zero leaked orphans)
    deadline_dead = time.monotonic() + 2.0
    while time.monotonic() < deadline_dead:
        try:
            os.kill(grandchild_pid, 0)
            time.sleep(0.05)
        except ProcessLookupError:
            break
    else:
        pytest.fail(f"grandchild pid {grandchild_pid} survived SIGTERM")

    all_spawns = store.list_spawns(run.id)
    assert [s.status for s in all_spawns] == [
        "complete",
        "failed",
        "timed_out",
        "timed_out",
        "terminated",
    ]
    assert all(s.ended_at is not None for s in all_spawns)
    assert [s for s in all_spawns if s.status == "started"] == []
