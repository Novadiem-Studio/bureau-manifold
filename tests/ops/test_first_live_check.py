"""`ops.first_live_check`: process fingerprints and fixed refusals (AC-15, AC-24), then the
seven criteria, tampers, `--report` and unknown slug against a real scripted run on Postgres
(AC-16, AC-25).
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn
from urllib.parse import urlsplit

import psycopg
import pytest
from psycopg import sql

from bureau.repositories.postgres import PostgresStore
from ops import first_live_check
from ops.first_live_check import (
    CRITERIA,
    DB_URL_REFUSED_MESSAGE,
    KIND_CLAUDE,
    KIND_WORKER,
    PROCESS_TABLE_UNREADABLE,
    REPORT_SECTIONS,
    find_leftover_processes,
    lists_pid,
    main,
)
from tests.ops.test_run_report import SECTION_COLUMNS
from tests.worker.test_worker_main import scripted_drain

REPO_ROOT = Path(__file__).resolve().parents[2]
SELF_PID = 4242


def _never_read_ps() -> str:
    raise AssertionError("ps must not be read")


def test_process_fingerprints() -> None:
    ps_text = "\n".join(
        [
            "  101 /opt/venv/bin/python -m bureau.worker.main",
            "  102 claude -p --output-format json --model sonnet --no-session-persistence"
            " --tools Read",
            "  103 claude",
            "  104 claude --model opus",
            f" {SELF_PID} python -m bureau.worker.main",
            "  105 grep claude",
            "  106 grep -p --output-format json --no-session-persistence claude",
            "  107 claude -p --output-format json --model sonnet",
            "  108 /usr/bin/python -m uvicorn bureau.api.main:app",
            "  109 claude --output-format json --no-session-persistence",
            "  110 /usr/bin/other-tool -p --output-format json --no-session-persistence",
            "not-a-pid claude -p --output-format json --no-session-persistence",
            "",
        ]
    )

    found = find_leftover_processes(ps_text, SELF_PID)

    assert found == [(101, KIND_WORKER), (102, KIND_CLAUDE)]
    for entry in found:
        assert len(entry) == 2
        pid, kind = entry
        assert isinstance(pid, int)
        assert kind in (KIND_WORKER, KIND_CLAUDE)


def test_lists_pid_needs_the_pid_to_lead_a_line() -> None:
    ps_text = f"  101 python -m bureau.worker.main\n  102 sleep {SELF_PID}\n"

    assert not lists_pid(ps_text, SELF_PID)
    assert not lists_pid("", SELF_PID)
    assert lists_pid(ps_text + f" {SELF_PID} python -m ops.first_live_check\n", SELF_PID)
    assert PROCESS_TABLE_UNREADABLE == "process table unreadable"


def test_bad_dsn_prints_class_name_only(capsys: pytest.CaptureFixture[str]) -> None:
    environ = {
        "BUREAU_DATABASE_URL": "host=db.atlas-service.invalid password='leak-canary"
    }

    code = main(["--run-slug", "no-such-run"], environ, ps_reader=_never_read_ps)

    out, err = capsys.readouterr()
    assert code == 1
    assert out == ""
    assert err == "Could not connect (ProgrammingError).\n"
    for stream in (out, err):
        assert "leak-canary" not in stream
        assert "db.atlas-service.invalid" not in stream


@pytest.mark.parametrize("dsn", [None, "", "   "])
def test_refuses_without_database_url(
    dsn: str | None, capsys: pytest.CaptureFixture[str]
) -> None:
    environ = {} if dsn is None else {"BUREAU_DATABASE_URL": dsn}

    code = main(["--run-slug", "no-such-run"], environ, ps_reader=_never_read_ps)

    out, err = capsys.readouterr()
    assert code == 2
    assert out == ""
    assert err == DB_URL_REFUSED_MESSAGE + "\n"


def test_module_entrypoint_refuses_with_an_empty_environment() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "ops.first_live_check", "--run-slug", "no-such-run"],
        cwd=REPO_ROOT,
        env={},
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert completed.returncode == 2
    assert completed.stdout == ""
    assert completed.stderr == DB_URL_REFUSED_MESSAGE + "\n"


# --- Postgres: a real scripted run (AC-16, AC-25) ---------------------------------------------

RUN_SLUG = "20261214-first-live-check"
UNKNOWN_SLUG = "no-such-run"


def _fail_git(*args: object, **kwargs: object) -> NoReturn:
    raise AssertionError("git must not be called")


class _PsSpy:
    def __init__(self, text: str = "") -> None:
        self.text = text
        self.calls = 0

    def __call__(self) -> str:
        self.calls += 1
        return self.text


class _GitSpy:
    """Records every `run_git` argv and delegates to the real seam."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self._real = first_live_check.run_git

    def __call__(
        self, args: list[str], *, cwd: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(args))
        return self._real(args, cwd=cwd)


@dataclass(frozen=True)
class _Parked:
    slug: str
    run_id: int
    bare_repo: Path
    branch: str
    worktree_path: str
    head_sha: str


def _park_scripted_run(store: PostgresStore, tmp_path: Path) -> _Parked:
    result = scripted_drain(store, tmp_path, run_slug=RUN_SLUG)
    assert result.exit_code == 0
    run = store.get_run_by_id(result.run.id)
    assert run is not None
    assert (run.status, run.phase) == ("awaiting_human", "awaiting_merge_approval")
    assert run.branch is not None
    assert run.worktree_path is not None
    assert run.head_sha is not None
    return _Parked(
        slug=run.slug,
        run_id=run.id,
        bare_repo=result.bare_repo,
        branch=run.branch,
        worktree_path=run.worktree_path,
        head_sha=run.head_sha,
    )


def _check(
    parked: _Parked,
    dsn: str,
    capsys: pytest.CaptureFixture[str],
    *,
    remote_url: str | None = None,
    ps_reader: Callable[[], str] | None = None,
) -> tuple[int, str, str]:
    remote = str(parked.bare_repo) if remote_url is None else remote_url
    code = main(
        ["--run-slug", parked.slug, "--remote-url", remote],
        environ={"BUREAU_DATABASE_URL": dsn},
        ps_reader=_self_only_ps if ps_reader is None else ps_reader,
    )
    out, err = capsys.readouterr()
    return code, out, err


def _fixed_ps(text: str) -> Callable[[], str]:
    return lambda: text


def _self_only_ps() -> str:
    """A clean host as `ps` shows it to the checker: its own line and nothing to report."""
    return f"  {os.getpid()} python -m ops.first_live_check --run-slug x\n"


def _assert_no_leak(
    out: str, err: str, parked: _Parked, tmp_path: Path, db_urls: dict[str, str]
) -> None:
    combined = out + err
    forbidden = [
        str(parked.bare_repo),
        parked.worktree_path,
        str(tmp_path),
        parked.branch,
        "Traceback",
        db_urls["service"],
        db_urls["owner"],
        urlsplit(db_urls["service"]).password or "service-password-missing",
        urlsplit(db_urls["owner"]).password or "owner-password-missing",
    ]
    for fragment in forbidden:
        assert fragment not in combined


def _expected(failures: dict[str, str]) -> str:
    return "".join(
        f"FAIL {name}: {failures[name]}\n" if name in failures else f"PASS {name}\n"
        for name in CRITERIA
    )


@contextlib.contextmanager
def _tampered(
    owner_dsn: str, table: str, column: str, row_ids: list[int], value: object
) -> Iterator[None]:
    """Set one column on some rows as the owner role, then put back each row's prior value."""
    assert row_ids
    target = sql.Identifier("bureau", table)
    name = sql.Identifier(column)
    with psycopg.connect(owner_dsn, autocommit=True) as conn:
        prior = conn.execute(
            sql.SQL("select id, {} from {} where id = any(%s)").format(name, target), (row_ids,)
        ).fetchall()
        assert sorted(int(r[0]) for r in prior) == sorted(row_ids)
        conn.execute(
            sql.SQL("update {} set {} = %s where id = any(%s)").format(target, name),
            (value, row_ids),
        )
    try:
        yield
    finally:
        with psycopg.connect(owner_dsn, autocommit=True) as conn:
            for row_id, old in prior:
                conn.execute(
                    sql.SQL("update {} set {} = %s where id = %s").format(target, name),
                    (old, row_id),
                )


def _ids(owner_dsn: str, query: str, run_id: int) -> list[int]:
    with psycopg.connect(owner_dsn) as conn:
        return [int(r[0]) for r in conn.execute(query, (run_id,)).fetchall()]


def _bare_git(bare_repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "--git-dir", str(bare_repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "GIT_AUTHOR_NAME": "Tamper",
            "GIT_AUTHOR_EMAIL": "tamper@example.invalid",
            "GIT_COMMITTER_NAME": "Tamper",
            "GIT_COMMITTER_EMAIL": "tamper@example.invalid",
        },
    )
    return completed.stdout.strip()


@contextlib.contextmanager
def _branch_moved(parked: _Parked) -> Iterator[str]:
    """Point the bare repo's branch at a new commit the run worktree never fetched."""
    ref = f"refs/heads/{parked.branch}"
    assert _bare_git(parked.bare_repo, "rev-parse", ref) == parked.head_sha
    tree = _bare_git(parked.bare_repo, "rev-parse", f"{parked.head_sha}^{{tree}}")
    moved = _bare_git(
        parked.bare_repo, "commit-tree", tree, "-p", parked.head_sha, "-m", "moved after review"
    )
    _bare_git(parked.bare_repo, "update-ref", ref, moved)
    try:
        yield moved
    finally:
        _bare_git(parked.bare_repo, "update-ref", ref, parked.head_sha)


@contextlib.contextmanager
def _branch_deleted(parked: _Parked) -> Iterator[None]:
    ref = f"refs/heads/{parked.branch}"
    _bare_git(parked.bare_repo, "update-ref", "-d", ref, parked.head_sha)
    try:
        yield
    finally:
        _bare_git(parked.bare_repo, "update-ref", ref, parked.head_sha)


@pytest.mark.postgres
def test_passes_on_a_parked_scripted_run_and_fails_each_tampered_criterion(
    migrated_db_urls: dict[str, str],
    store: PostgresStore,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dsn = migrated_db_urls["service"]
    owner_dsn = migrated_db_urls["owner"]
    parked = _park_scripted_run(store, tmp_path)
    run_id = parked.run_id
    capsys.readouterr()

    def check_once(failures: dict[str, str], **kwargs: Any) -> None:
        code, out, err = _check(parked, dsn, capsys, **kwargs)
        assert out == _expected(failures)
        assert err == ""
        assert code == (1 if failures else 0)
        _assert_no_leak(out, err, parked, tmp_path, migrated_db_urls)

    # Untouched: seven PASS lines, exit 0.
    check_once({})

    spawn_ids = _ids(
        owner_dsn, "select id from bureau.spawns where run_id = %s order by id", run_id
    )
    spawn_id = spawn_ids[0]
    with _tampered(owner_dsn, "spawns", "output_tokens", [spawn_id], 0):
        check_once({"spawn_tokens": f"missing or zero token counts 1 ({spawn_id})"})

    with _tampered(owner_dsn, "spawns", "status", [spawn_id], "started"):
        check_once({"no_started_spawns": f"started spawns 1 ({spawn_id})"})

    mage_ids = _ids(
        owner_dsn, "select id from bureau.spawns where run_id = %s and role = 'mage'", run_id
    )
    with _tampered(owner_dsn, "spawns", "role", mage_ids, "systemsmith"):
        check_once({"spawn_tokens": "no mage spawn"})

    verdict_ids = _ids(
        owner_dsn,
        "select id from bureau.verdicts where run_id = %s and review_mode = 'build_diff'"
        " order by id desc limit 1",
        run_id,
    )
    with _tampered(owner_dsn, "verdicts", "diff_sha", verdict_ids, "0" * 64):
        check_once({"verdict_diff": "diff hash differs"})

    artifact_ids = _ids(
        owner_dsn,
        "select artifact_version_id from bureau.verdicts where run_id = %s"
        " and review_mode = 'build_diff' and artifact_version_id is not null"
        " order by id desc limit 1",
        run_id,
    )
    with _tampered(owner_dsn, "artifact_versions", "sha256", artifact_ids, "0" * 64):
        check_once({"verdict_diff": "artifact hash differs"})

    with _tampered(owner_dsn, "runs", "head_sha", [run_id], "0" * 40):
        check_once({"verdict_head": "verdict head differs from run head"})

    with _branch_moved(parked):
        check_once({"verdict_head": "pushed head differs", "verdict_diff": "diff unavailable"})

    with _branch_deleted(parked):
        check_once({"verdict_head": "branch not on remote", "verdict_diff": "no pushed head"})

    git_spy = _GitSpy()
    monkeypatch.setattr(first_live_check, "run_git", git_spy)
    check_once(
        {"verdict_head": "remote unreadable", "verdict_diff": "no pushed head"},
        remote_url=str(tmp_path / "no-such-remote.git"),
    )
    assert [call[0] for call in git_spy.calls] == ["ls-remote"]
    monkeypatch.undo()

    job_ids = _ids(owner_dsn, "select id from bureau.worker_jobs where run_id = %s", run_id)
    assert len(job_ids) == 1
    with _tampered(owner_dsn, "worker_jobs", "status", job_ids, "leased"):
        check_once({"no_leased_job": f"leased jobs 1 ({job_ids[0]})"})

    worker_pid = os.getpid() + 1
    check_once(
        {"no_leftover_process": f"leftover processes 1 ({worker_pid} worker)"},
        ps_reader=lambda: _self_only_ps()
        + f"  {worker_pid} /opt/venv/bin/python -m bureau.worker.main\n",
    )

    # A `ps` that cannot see the checker itself (sandboxed, filtered) is not an all-clear.
    for unreadable in ("", f"  {worker_pid} /usr/libexec/logd\n"):
        check_once(
            {"no_leftover_process": "process table unreadable"},
            ps_reader=_fixed_ps(unreadable),
        )

    # Every tamper restored: the run passes again.
    check_once({})


@pytest.mark.postgres
def test_report_flag_prints_six_sections(
    migrated_db_urls: dict[str, str],
    store: PostgresStore,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parked = _park_scripted_run(store, tmp_path)
    capsys.readouterr()
    monkeypatch.setattr(first_live_check, "run_git", _fail_git)
    ps_spy = _PsSpy()

    code = main(
        ["--run-slug", parked.slug, "--report"],
        environ={"BUREAU_DATABASE_URL": migrated_db_urls["service"]},
        ps_reader=ps_spy,
    )

    out, err = capsys.readouterr()
    assert code == 0
    assert err == ""
    assert ps_spy.calls == 0
    lines = out.splitlines()
    headers = [(i, line) for i, line in enumerate(lines) if line.startswith("## ")]
    assert [line for _, line in headers] == [f"## {title}" for title, _ in SECTION_COLUMNS]
    assert [title for title, _ in SECTION_COLUMNS] == list(REPORT_SECTIONS)
    for (index, _), (_, columns) in zip(headers, SECTION_COLUMNS, strict=True):
        assert lines[index + 1] == "\t".join(columns)
    for line in lines:
        assert not line.startswith(("PASS", "FAIL"))
    _assert_no_leak(out, err, parked, tmp_path, migrated_db_urls)


@pytest.mark.postgres
def test_unknown_slug_fails_every_criterion(
    migrated_db_urls: dict[str, str],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(first_live_check, "run_git", _fail_git)
    ps_spy = _PsSpy("  4243 python -m bureau.worker.main\n")

    code = main(
        ["--run-slug", UNKNOWN_SLUG],
        environ={"BUREAU_DATABASE_URL": migrated_db_urls["service"]},
        ps_reader=ps_spy,
    )

    out, err = capsys.readouterr()
    assert code == 1
    assert err == ""
    assert out == "FAIL run_state: run not found\n" + "".join(
        f"FAIL {name}: no run\n" for name in CRITERIA[1:]
    )
    assert ps_spy.calls == 0


@pytest.mark.postgres
def test_report_for_unknown_slug(
    migrated_db_urls: dict[str, str],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(first_live_check, "run_git", _fail_git)
    ps_spy = _PsSpy()

    code = main(
        ["--run-slug", UNKNOWN_SLUG, "--report"],
        environ={"BUREAU_DATABASE_URL": migrated_db_urls["service"]},
        ps_reader=ps_spy,
    )

    out, err = capsys.readouterr()
    assert code == 1
    assert out == ""
    assert err == "Run not found.\n"
    assert ps_spy.calls == 0
