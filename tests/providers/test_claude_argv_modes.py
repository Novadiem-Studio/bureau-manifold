"""`build_claude_argv` modes, pinned by exact list equality (run-local AC-16).

The pure builder is called directly; no provider runs and no `claude` binary is needed.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from bureau.providers.base import SpawnSpec
from bureau.providers.claude_cli import build_claude_argv

SCHEMA = '{"type":"object"}'


def _spec(cwd: Path, *, isolated: bool, read_only: bool, json_schema: str | None) -> SpawnSpec:
    return SpawnSpec(
        run_id=1,
        role="architect",
        host="claude",
        configured_model="opus",
        actual_model="opus-actual",
        attempt_no=1,
        prompt="unused",
        cwd=cwd,
        isolated=isolated,
        read_only=read_only,
        json_schema=json_schema,
    )


def _base(json_schema: str | None) -> list[str]:
    base = [
        "claude",
        "-p",
        "--output-format",
        "json",
        "--model",
        "opus-actual",
        "--no-session-persistence",
    ]
    if json_schema is not None:
        base.extend(["--json-schema", json_schema])
    return base


@pytest.mark.parametrize("json_schema", [None, SCHEMA])
@pytest.mark.parametrize("read_only", [True, False])
def test_isolated_argv_is_unchanged(
    tmp_path: Path, read_only: bool, json_schema: str | None
) -> None:
    argv = build_claude_argv(
        "claude", _spec(tmp_path, isolated=True, read_only=read_only, json_schema=json_schema)
    )
    assert argv == [
        *_base(json_schema),
        "--setting-sources",
        "",
        "--strict-mcp-config",
        "--add-dir",
        str(tmp_path),
        "--tools",
        "Read",
    ]


@pytest.mark.parametrize("json_schema", [None, SCHEMA])
def test_coder_argv_is_unchanged(tmp_path: Path, json_schema: str | None) -> None:
    argv = build_claude_argv(
        "claude", _spec(tmp_path, isolated=False, read_only=False, json_schema=json_schema)
    )
    assert argv == [
        *_base(json_schema),
        "--permission-mode",
        "acceptEdits",
        "--allowedTools",
        "Read",
        "Edit",
        "Write",
        "Glob",
        "Grep",
        "Bash",
    ]


@pytest.mark.parametrize("json_schema", [None, SCHEMA])
def test_warm_read_only_argv_explores_without_write_or_shell(
    tmp_path: Path, json_schema: str | None
) -> None:
    argv = build_claude_argv(
        "claude", _spec(tmp_path, isolated=False, read_only=True, json_schema=json_schema)
    )
    assert argv == [
        *_base(json_schema),
        "--setting-sources",
        "",
        "--strict-mcp-config",
        "--tools",
        "Read",
        "Glob",
        "Grep",
    ]
