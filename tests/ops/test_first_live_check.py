"""`ops.first_live_check`: process fingerprints and fixed refusals, no database (AC-15, AC-24).

The database-backed criteria, tampers and `--report` path are proven in the Postgres tests.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from ops.first_live_check import (
    DB_URL_REFUSED_MESSAGE,
    KIND_CLAUDE,
    KIND_WORKER,
    find_leftover_processes,
    main,
)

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
