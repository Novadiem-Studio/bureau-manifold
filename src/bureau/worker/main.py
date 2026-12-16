"""Drain-and-exit worker entrypoint: process every pending job, then exit (D-6..D-10).

    BUREAU_DATABASE_URL=... .venv/bin/python -m bureau.worker.main

Exit codes (D-7): 0 drained; 1 a step or database error; 2 a configuration refusal;
`128 + signum` after `SIGTERM`/`SIGINT`. Every refusal and failure prints a fixed line to
stderr with at most an exception class name, never a configured value or exception text.
This module does not import `bureau.api`, which would load FastAPI into the worker process.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Protocol

from bureau.providers.base import SignalTerminatedError, install_termination_signals
from bureau.providers.claude_cli import ClaudeCliProvider
from bureau.repositories import PostgresStore, Store
from bureau.worker.git_ops import GitWorktreeManager
from bureau.worker.github_delivery import GhCliDeliveryTransport
from bureau.worker.runner import StepWorker

WORKER_DIR_NAME = "bureau-manifold-worker"
DB_URL_REFUSED_MESSAGE = "Refused: BUREAU_DATABASE_URL is not set."
STORE_FAILED_MESSAGE = "Could not open the database ({name})."
WORKER_STOPPED_MESSAGE = "Worker stopped: {name}."
ENV_DATABASE_URL = "BUREAU_DATABASE_URL"

_POOL_LOGGER = "psycopg.pool"
_SIGNAL_EXIT_BASE = 128


class SupportsStepOnce(Protocol):
    def step_once(self) -> bool: ...


def drain(worker: SupportsStepOnce) -> int:
    """Step until the queue is empty; a signal aborts the current step through its `finally`s.

    The handler covers the whole loop, not only each spawn, so a `SIGTERM` between spawns
    (gates, git push, database calls) still unwinds the step instead of killing Python (D-6).
    """
    try:
        with install_termination_signals():
            while worker.step_once():
                pass
    except SignalTerminatedError as exc:
        return _SIGNAL_EXIT_BASE + exc.signum
    except Exception as exc:
        # Class name only: a step error can quote a DSN, remote URL or path.
        print(WORKER_STOPPED_MESSAGE.format(name=type(exc).__name__), file=sys.stderr)
        return 1
    return 0


def build_worker(store: Store) -> StepWorker:
    """The production `StepWorker`: host `claude` login (D-9), `gh` delivery, temp-dir git (D-8)."""
    # shortcut: temp-dir mirrors and worktrees can be cleaned by the OS after days, move to a
    # configured volume in 4b.
    root = Path(tempfile.gettempdir()) / WORKER_DIR_NAME
    return StepWorker(
        worker_id=f"drain-{os.getpid()}",
        store=store,
        provider=ClaudeCliProvider(),
        git_manager=GitWorktreeManager(
            mirrors_root=root / "mirrors",
            worktrees_root=root / "worktrees",
        ),
        delivery=GhCliDeliveryTransport(),
    )


def _default_store_factory(dsn: str) -> Store:
    """Build the pool, then prove it with one read (D-10 amended; mirrors the API's factory).

    `PostgresStore` opens its pool without waiting for a connection, so a bad or unreachable
    DSN never raises on construction; the round trip makes it raise here instead (after the
    pool's 30 s checkout timeout), and the half-built store is closed. The pool's retry
    warnings quote the conninfo error, which can carry DSN fragments, so its logger is
    silenced first; with no handler it would reach stderr via logging's last-resort handler.
    """
    pool_log = logging.getLogger(_POOL_LOGGER)
    if not any(isinstance(h, logging.NullHandler) for h in pool_log.handlers):
        pool_log.addHandler(logging.NullHandler())
    pool_log.propagate = False
    store = PostgresStore(dsn, min_size=1, max_size=4)
    try:
        store.get_routing_snapshot()
    except BaseException:
        store.close()
        raise
    return store


def main(
    argv: list[str] | None = None,
    environ: Mapping[str, str] | None = None,
    *,
    store_factory: Callable[[str], Store] = _default_store_factory,
    drain_fn: Callable[[SupportsStepOnce], int] = drain,
) -> int:
    parser = argparse.ArgumentParser(
        description="Drain every pending Manifold worker job, then exit."
    )
    parser.parse_args(argv)

    env: Mapping[str, str] = environ if environ is not None else os.environ
    dsn = env.get(ENV_DATABASE_URL, "")
    if not dsn.strip():
        print(DB_URL_REFUSED_MESSAGE, file=sys.stderr)
        return 2

    try:
        store = store_factory(dsn)
    except Exception as exc:
        # Class name only: a driver message can carry the DSN, host or password.
        print(STORE_FAILED_MESSAGE.format(name=type(exc).__name__), file=sys.stderr)
        return 1

    try:
        try:
            worker = build_worker(store)
        except Exception as exc:
            # The temp-dir mkdir can fail; its message would name the path.
            print(WORKER_STOPPED_MESSAGE.format(name=type(exc).__name__), file=sys.stderr)
            return 1
        return drain_fn(worker)
    finally:
        store.close()


if __name__ == "__main__":
    sys.exit(main(environ=os.environ))
