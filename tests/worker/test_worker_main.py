"""`bureau.worker.main`: drain-and-exit worker (AC-7, AC-8, AC-9, AC-10, AC-24 worker).

Unit seams: `drain` takes any steppable, `main` takes injected `store_factory` and `drain_fn`,
so no database, `claude`, `git` or `gh` process is reached.
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import psycopg
import pytest

from bureau.repositories import Store
from bureau.worker import main as worker_main
from bureau.worker.main import (
    DB_URL_REFUSED_MESSAGE,
    ENV_DATABASE_URL,
    WORKER_DIR_NAME,
    SupportsStepOnce,
    drain,
    main,
)
from bureau.worker.runner import StepWorker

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
