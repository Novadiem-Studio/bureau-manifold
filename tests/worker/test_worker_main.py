"""`bureau.worker.main`: drain-and-exit worker (AC-7..AC-13b, AC-24 worker).

Unit seams: `drain` takes any steppable, `main` takes injected `store_factory` and `drain_fn`,
so no database, `claude`, `git` or `gh` process is reached. The Postgres tests at the bottom
drive the real queue: an empty drain, one scripted job, and a real `SIGTERM` mid-spawn and
mid-gate in a subprocess.
"""

from __future__ import annotations

import contextlib
import logging
import os
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn, cast

import psycopg
import pytest

from bureau.models import ProjectGate, Run
from bureau.repositories import Store
from bureau.repositories.postgres import PostgresStore
from bureau.services import control_plane
from bureau.worker import main as worker_main
from bureau.worker.git_ops import GitWorktreeManager
from bureau.worker.github_delivery import LocalBareRepoDeliveryTransport
from bureau.worker.main import (
    DB_URL_REFUSED_MESSAGE,
    ENV_DATABASE_URL,
    WORKER_DIR_NAME,
    SupportsStepOnce,
    drain,
    main,
)
from bureau.worker.runner import StepWorker
from tests.api.test_mcp_and_e2e_build_review_cold import (
    _init_bare_repo_with_seed_code,
    _ScriptedBuildAndColdReviewProvider,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DSN = "postgresql://atlas:atlas-pass-canary@db.atlas-service.invalid/bureau"


class _Steps:
    """A steppable that answers from a script and counts calls."""

    def __init__(self, *answers: bool) -> None:
        self._answers = list(answers)
        self.calls = 0

    def step_once(self) -> bool:
        self.calls += 1
        return self._answers.pop(0)


class _Signaller:
    """A steppable whose first step sends this process a real signal."""

    def __init__(self, signum: int) -> None:
        self._signum = signum
        self.calls = 0

    def step_once(self) -> bool:
        self.calls += 1
        os.kill(os.getpid(), self._signum)
        return True


class _Raiser:
    def __init__(self) -> None:
        self.calls = 0

    def step_once(self) -> bool:
        self.calls += 1
        raise RuntimeError("secret-ish detail")


class _ClosingStore:
    def __init__(self) -> None:
        self.closed = 0

    def close(self) -> None:
        self.closed += 1


class _DrainRecorder:
    def __init__(self, code: int = 0) -> None:
        self.workers: list[SupportsStepOnce] = []
        self._code = code

    def __call__(self, worker: SupportsStepOnce) -> int:
        self.workers.append(worker)
        return self._code


def test_drain_returns_zero_when_step_once_is_false(capsys: pytest.CaptureFixture[str]) -> None:
    worker = _Steps(False)

    assert drain(worker) == 0

    assert worker.calls == 1
    assert capsys.readouterr() == ("", "")


def test_drain_steps_until_the_queue_is_empty() -> None:
    worker = _Steps(True, True, False)

    assert drain(worker) == 0

    assert worker.calls == 3


@pytest.mark.parametrize(
    ("signum", "code"),
    [(signal.SIGTERM, 143), (signal.SIGINT, 130)],
    ids=["sigterm", "sigint"],
)
def test_a_signal_during_a_step_stops_the_drain(
    signum: signal.Signals, code: int, capsys: pytest.CaptureFixture[str]
) -> None:
    term_before = signal.getsignal(signal.SIGTERM)
    int_before = signal.getsignal(signal.SIGINT)
    worker = _Signaller(signum)

    assert drain(worker) == code

    assert worker.calls == 1
    assert signal.getsignal(signal.SIGTERM) == term_before
    assert signal.getsignal(signal.SIGINT) == int_before
    assert capsys.readouterr() == ("", "")


def test_a_step_exception_returns_one_with_the_class_name_only(
    capsys: pytest.CaptureFixture[str],
) -> None:
    worker = _Raiser()

    assert drain(worker) == 1

    assert worker.calls == 1
    out, err = capsys.readouterr()
    assert err == "Worker stopped: RuntimeError.\n"
    assert out == ""
    assert "secret-ish" not in out + err


@pytest.mark.parametrize("dsn", [None, "", "   "], ids=["unset", "empty", "blank"])
def test_main_refuses_without_database_url(
    dsn: str | None, capsys: pytest.CaptureFixture[str]
) -> None:
    environ = {} if dsn is None else {ENV_DATABASE_URL: dsn}
    factory_calls: list[str] = []
    drain_fn = _DrainRecorder()

    def factory(value: str) -> Store:
        factory_calls.append(value)
        return cast(Store, _ClosingStore())

    assert main([], environ, store_factory=factory, drain_fn=drain_fn) == 2

    out, err = capsys.readouterr()
    assert err == DB_URL_REFUSED_MESSAGE + "\n"
    assert out == ""
    assert factory_calls == [] and drain_fn.workers == []


def test_module_entrypoint_refuses_with_an_empty_environment() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "bureau.worker.main"],
        cwd=REPO_ROOT,
        env={},
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 2
    assert result.stderr == DB_URL_REFUSED_MESSAGE + "\n"
    assert result.stdout == ""


def test_store_factory_error_prints_class_name_only(capsys: pytest.CaptureFixture[str]) -> None:
    drain_fn = _DrainRecorder()

    def failing_factory(dsn: str) -> Store:
        raise psycopg.ProgrammingError(
            "bad conninfo password=leak-canary host=db.atlas-service.invalid"
        )

    code = main([], {ENV_DATABASE_URL: DSN}, store_factory=failing_factory, drain_fn=drain_fn)

    assert code == 1
    out, err = capsys.readouterr()
    assert err == "Could not open the database (ProgrammingError).\n"
    for leaked in ("leak-canary", "db.atlas-service.invalid", "Traceback"):
        assert leaked not in out and leaked not in err
    assert drain_fn.workers == []


def test_main_drains_a_built_worker_and_closes_the_store(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    store = _ClosingStore()
    drain_fn = _DrainRecorder(code=143)

    code = main(
        [],
        {ENV_DATABASE_URL: DSN},
        store_factory=lambda dsn: cast(Store, store),
        drain_fn=drain_fn,
    )

    assert code == 143
    assert len(drain_fn.workers) == 1 and isinstance(drain_fn.workers[0], StepWorker)
    assert store.closed == 1
    assert (tmp_path / WORKER_DIR_NAME / "mirrors").is_dir()
    assert (tmp_path / WORKER_DIR_NAME / "worktrees").is_dir()
    assert capsys.readouterr() == ("", "")


def test_a_worker_build_error_prints_the_class_name_only_and_closes_the_store(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    leaked_path = "/srv/atlas-service/worker-canary/mirrors"

    def failing_manager(**kwargs: object) -> object:
        raise OSError(f"[Errno 13] Permission denied: '{leaked_path}'")

    monkeypatch.setattr(worker_main, "GitWorktreeManager", failing_manager)
    store = _ClosingStore()
    drain_fn = _DrainRecorder()

    code = main(
        [],
        {ENV_DATABASE_URL: DSN},
        store_factory=lambda dsn: cast(Store, store),
        drain_fn=drain_fn,
    )

    assert code == 1
    out, err = capsys.readouterr()
    assert err == "Worker stopped: OSError.\n"
    assert out == ""
    for leaked in (leaked_path, "worker-canary", "Permission denied", "Traceback"):
        assert leaked not in out and leaked not in err
    assert drain_fn.workers == []
    assert store.closed == 1


@pytest.fixture()
def _pool_logger_restored() -> Iterator[None]:
    """The default factory silences `psycopg.pool` process-wide; undo it for other tests."""
    pool_log = logging.getLogger("psycopg.pool")
    handlers, propagate = list(pool_log.handlers), pool_log.propagate
    try:
        yield
    finally:
        pool_log.handlers[:] = handlers
        pool_log.propagate = propagate


# Fails conninfo parsing with no network; psycopg's error quotes the stray token.
MALFORMED_DSN = "host=db.atlas-service.invalid leak-canary"


@pytest.mark.usefixtures("_pool_logger_restored")
def test_default_store_factory_refuses_a_malformed_dsn_without_leaking_it(
    capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    drain_fn = _DrainRecorder()

    # Real default factory: the pool never raises on construction, only the round trip does
    # (after the pool's ~30 s checkout timeout).
    code = main([], {ENV_DATABASE_URL: MALFORMED_DSN}, drain_fn=drain_fn)

    assert code == 1
    out, err = capsys.readouterr()
    assert err == "Could not open the database (StorageUnavailableError).\n"
    assert out == ""
    logged = caplog.text + "".join(str(r.args) for r in caplog.records)
    for fragment in ("leak-canary", "db.atlas-service.invalid", "connection info"):
        assert fragment not in out and fragment not in err and fragment not in logged
    assert drain_fn.workers == []


# --- Postgres: the real queue (AC-11, AC-12, AC-13, AC-13b) -----------------------------------

GITHUB_REPO = "acme-org/atlas-service"
PROJECT_SLUG = "atlas-service"
UNITTEST_GATE = ProjectGate(name="unittest", command="python3 -m unittest")
SRC_ROOT = REPO_ROOT / "src"
# A drained subprocess should exit within this after SIGTERM; it only unwinds and closes rows.
SIGTERM_EXIT_TIMEOUT_S = 15.0
# Popen returns once the child has exec'd, a few instructions before the worker enters its
# `try`; the pid file is written later still, so a short settle makes the signal land inside
# the guarded call (`communicate`) rather than in that gap.
SIGNAL_SETTLE_S = 0.2


def create_queued_run(
    store: Store, *, slug: str, gates: Sequence[ProjectGate] = (UNITTEST_GATE,)
) -> Run:
    """Register the invented project and create a run on the `run_create` path (one job)."""
    control_plane.upsert_project(
        store,
        slug=PROJECT_SLUG,
        github_repo=GITHUB_REPO,
        default_base_branch="main",
        gates=gates,
        stack_tags=("python",),
    )
    return control_plane.create_run(
        store,
        slug=slug,
        project_slug=PROJECT_SLUG,
        title="Add multiply helper and unit test",
        workflow="build-review-cold",
        initial_prompt="Add multiply(a, b) to calc.py with unit test coverage.",
    )


@dataclass(frozen=True)
class ScriptedDrain:
    run: Run
    bare_repo: Path
    exit_code: int


def scripted_drain(
    store: PostgresStore, tmp_path: Path, *, run_slug: str = "20261214-scripted-drain"
) -> ScriptedDrain:
    """Queue one run and `drain` it with the scripted provider against a local bare repo.

    The run parks at `awaiting_human` / `awaiting_merge_approval` with its PR open on the bare
    repo. Shared with `tests/ops/test_first_live_check.py` (prompt 08).
    """
    bare_repo = _init_bare_repo_with_seed_code(tmp_path)
    run = create_queued_run(store, slug=run_slug)
    stage_root = tmp_path / "cold_stage"
    stage_root.mkdir()
    worker = StepWorker(
        worker_id="drain-scripted",
        store=store,
        provider=_ScriptedBuildAndColdReviewProvider(),
        git_manager=GitWorktreeManager(
            mirrors_root=tmp_path / "mirrors",
            worktrees_root=tmp_path / "worktrees",
            repo_url_resolver={GITHUB_REPO: str(bare_repo)},
        ),
        delivery=LocalBareRepoDeliveryTransport({GITHUB_REPO: bare_repo}),
        stage_root=stage_root,
    )
    return ScriptedDrain(run=run, bare_repo=bare_repo, exit_code=drain(worker))


def _rows(dsn: str, sql: str, params: Sequence[object] = ()) -> list[tuple[object, ...]]:
    with psycopg.connect(dsn) as conn:
        return list(conn.execute(sql, params).fetchall())


def _jobs(dsn: str, run_id: int) -> list[tuple[object, ...]]:
    return _rows(
        dsn,
        "select status, attempts, leased_by from bureau.worker_jobs where run_id = %s",
        (run_id,),
    )


def _start_drain_subprocess(
    tmp_path: Path, *, dsn: str, bare_repo: Path, provider_lines: str
) -> subprocess.Popen[bytes]:
    """`sys.exit(drain(worker))` in its own Python, so the test can send it a real `SIGTERM`."""
    script = tmp_path / "drain_worker.py"
    script.write_text(
        "import pathlib, sys\n"
        f"sys.path.insert(0, {str(SRC_ROOT)!r})\n"
        f"sys.path.insert(0, {str(REPO_ROOT)!r})\n"
        "from bureau.repositories.postgres import PostgresStore\n"
        "from bureau.worker.git_ops import GitWorktreeManager\n"
        "from bureau.worker.github_delivery import LocalBareRepoDeliveryTransport\n"
        "from bureau.worker.main import drain\n"
        "from bureau.worker.runner import StepWorker\n"
        f"{provider_lines}"
        f"root = pathlib.Path({str(tmp_path)!r})\n"
        f"bare = pathlib.Path({str(bare_repo)!r})\n"
        "(root / 'cold_stage').mkdir(exist_ok=True)\n"
        f"store = PostgresStore({dsn!r}, min_size=1, max_size=2)\n"
        "try:\n"
        "    worker = StepWorker(\n"
        "        worker_id='drain-sigterm',\n"
        "        store=store,\n"
        "        provider=provider,\n"
        "        git_manager=GitWorktreeManager(\n"
        "            mirrors_root=root / 'mirrors',\n"
        "            worktrees_root=root / 'worktrees',\n"
        f"            repo_url_resolver={{{GITHUB_REPO!r}: str(bare)}},\n"
        "        ),\n"
        f"        delivery=LocalBareRepoDeliveryTransport({{{GITHUB_REPO!r}: bare}}),\n"
        "        stage_root=root / 'cold_stage',\n"
        "    )\n"
        "    code = drain(worker)\n"
        "finally:\n"
        "    store.close()\n"
        "sys.exit(code)\n",
        encoding="utf-8",
    )
    # Files, not pipes: nobody reads the child's output until it exits, and a full pipe blocks.
    with (tmp_path / "drain.out").open("wb") as out, (tmp_path / "drain.err").open("wb") as err:
        return subprocess.Popen([sys.executable, str(script)], stdout=out, stderr=err)


def _wait_until(
    ready: Callable[[], bool], proc: subprocess.Popen[bytes], tmp_path: Path, what: str
) -> None:
    deadline = time.monotonic() + 30.0
    while time.monotonic() < deadline:
        if ready():
            return
        if proc.poll() is not None:
            err = (tmp_path / "drain.err").read_text(encoding="utf-8", errors="replace")
            pytest.fail(f"drain subprocess exited {proc.returncode} before {what}:\n{err}")
        time.sleep(0.05)
    proc.kill()
    proc.wait(timeout=5)
    pytest.fail(f"drain subprocess never reached {what}")


def _sigterm(proc: subprocess.Popen[bytes]) -> int:
    time.sleep(SIGNAL_SETTLE_S)
    os.kill(proc.pid, signal.SIGTERM)
    try:
        return proc.wait(timeout=SIGTERM_EXIT_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)
        pytest.fail("drain subprocess did not exit after SIGTERM")


def _kill_leftovers(proc: subprocess.Popen[bytes], pid_file: Path) -> None:
    """On any exit from a SIGTERM test, leave nothing running on a shared CI box."""
    if proc.poll() is None:
        proc.kill()
        proc.wait(timeout=5)
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return
    for kill in (os.killpg, os.kill):
        with contextlib.suppress(ProcessLookupError):
            kill(pid, signal.SIGKILL)


def _gone_within(probe: Callable[[], None], seconds: float = 2.0) -> bool:
    """True once `probe` raises `ProcessLookupError` (process or group gone)."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            probe()
        except ProcessLookupError:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


@pytest.mark.postgres
@pytest.mark.usefixtures("_pool_logger_restored")
def test_main_on_an_empty_queue_exits_zero_and_claims_nothing(
    migrated_db_urls: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    dsn = migrated_db_urls["service"]
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    def no_process(*args: object, **kwargs: object) -> NoReturn:
        pytest.fail("an empty drain started a process (claude, git or gh)")

    # Every claude, git and gh call (and so any network reach) goes through Popen.
    monkeypatch.setattr(subprocess, "Popen", no_process)
    drained: list[SupportsStepOnce] = []

    def recording_drain(worker: SupportsStepOnce) -> int:
        drained.append(worker)
        return drain(worker)

    code = main([], {ENV_DATABASE_URL: dsn}, drain_fn=recording_drain)

    assert code == 0
    assert len(drained) == 1 and isinstance(drained[0], StepWorker)
    assert _rows(dsn, "select count(*) from bureau.worker_jobs") == [(0,)]
    assert _rows(dsn, "select count(*) from bureau.spawns") == [(0,)]
    assert capsys.readouterr() == ("", "")


@pytest.mark.postgres
def test_drain_processes_one_queued_job_exactly_once(
    migrated_db_urls: dict[str, str], store: PostgresStore, tmp_path: Path
) -> None:
    dsn = migrated_db_urls["service"]

    result = scripted_drain(store, tmp_path)

    assert result.exit_code == 0
    # `complete_job` keeps `leased_by` as a record of who finished it; only the status counts.
    assert [job[:2] for job in _jobs(dsn, result.run.id)] == [("done", 1)]
    assert _rows(dsn, "select count(*) from bureau.worker_jobs where status = 'leased'") == [(0,)]
    spawns = store.list_spawns(result.run.id)
    assert [s.role for s in spawns] == ["mage", "mage", "cold_reviewer"]
    assert [s for s in spawns if s.status == "started"] == []
    assert all(s.status == "complete" and s.ended_at is not None for s in spawns)
    parked = store.get_run_by_id(result.run.id)
    assert parked is not None
    assert (parked.status, parked.phase) == ("awaiting_human", "awaiting_merge_approval")


@pytest.mark.postgres
def test_sigterm_mid_spawn_leaves_no_started_spawn_and_no_lease(
    migrated_db_urls: dict[str, str], store: PostgresStore, tmp_path: Path
) -> None:
    """The spawn runner traps the signal itself; this pins `drain` turning it into exit 143."""
    dsn = migrated_db_urls["service"]
    bare_repo = _init_bare_repo_with_seed_code(tmp_path)
    run = create_queued_run(store, slug="20261214-sigterm-mid-spawn")
    cli_pid_file = tmp_path / "cli.pid"
    fake_cli = tmp_path / "fake_claude.py"
    fake_cli.write_text(
        f"#!{sys.executable}\n"
        "import os, pathlib, time\n"
        f"pathlib.Path({str(cli_pid_file)!r}).write_text(str(os.getpid()))\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    fake_cli.chmod(0o755)
    proc = _start_drain_subprocess(
        tmp_path,
        dsn=dsn,
        bare_repo=bare_repo,
        provider_lines=(
            "from bureau.providers.claude_cli import ClaudeCliProvider\n"
            f"provider = ClaudeCliProvider(claude_bin={str(fake_cli)!r})\n"
        ),
    )

    def spawn_running() -> bool:
        started = [s for s in store.list_spawns(run.id) if s.status == "started"]
        return bool(started) and cli_pid_file.exists() and cli_pid_file.read_text() != ""

    try:
        _wait_until(spawn_running, proc, tmp_path, "a started spawn with the fake CLI running")
        cli_pid = int(cli_pid_file.read_text(encoding="utf-8").strip())

        assert _sigterm(proc) == 143

        spawns = store.list_spawns(run.id)
        assert spawns
        assert [s for s in spawns if s.status == "started"] == []
        assert spawns[-1].status == "terminated"
        assert spawns[-1].ended_at is not None
        assert _jobs(dsn, run.id) == [("pending", 1, None)]
        assert _gone_within(lambda: os.kill(cli_pid, 0)), "fake claude survived SIGTERM"
    finally:
        _kill_leftovers(proc, cli_pid_file)


@pytest.mark.postgres
def test_sigterm_during_a_gate_leaves_no_started_spawn_and_no_lease(
    migrated_db_urls: dict[str, str], store: PostgresStore, tmp_path: Path
) -> None:
    dsn = migrated_db_urls["service"]
    bare_repo = _init_bare_repo_with_seed_code(tmp_path)
    gate_pid_file = tmp_path / "gate.pid"
    # The gate environment is scrubbed, so the pid file path is an absolute literal.
    slow_gate = ProjectGate(
        name="slow", command=f"echo $$ > {shlex.quote(str(gate_pid_file))}; exec sleep 60"
    )
    run = create_queued_run(store, slug="20261214-sigterm-mid-gate", gates=(slow_gate,))
    proc = _start_drain_subprocess(
        tmp_path,
        dsn=dsn,
        bare_repo=bare_repo,
        provider_lines=(
            "from tests.api.test_mcp_and_e2e_build_review_cold import"
            " _ScriptedBuildAndColdReviewProvider\n"
            "provider = _ScriptedBuildAndColdReviewProvider()\n"
        ),
    )

    def gate_running() -> bool:
        return gate_pid_file.exists() and gate_pid_file.read_text().strip() != ""

    try:
        _wait_until(gate_running, proc, tmp_path, "the gate command")
        gate_pid = int(gate_pid_file.read_text(encoding="utf-8").strip())
        # Without its own group, killpg(gate_pid, 0) would pass vacuously after the signal.
        assert os.getpgid(gate_pid) == gate_pid, "gate does not lead its own process group"

        assert _sigterm(proc) == 143

        spawns = store.list_spawns(run.id)
        assert [(s.role, s.status) for s in spawns] == [("mage", "complete")]
        assert _jobs(dsn, run.id) == [("pending", 1, None)]
        assert _gone_within(lambda: os.kill(gate_pid, 0)), "gate process survived SIGTERM"
        assert _gone_within(lambda: os.killpg(gate_pid, 0)), "gate process group survived"
    finally:
        _kill_leftovers(proc, gate_pid_file)
