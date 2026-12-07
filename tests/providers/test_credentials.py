"""CredentialProvider seam (FR-12.2, R-12, AC-12): token source, refusals, key allowlist, per-spawn
read. `test_claude_cli_env_strips_api_key_disables_auto_memory_and_checks_token_mode` in
`tests/worker/test_cold_stager.py` pins the legacy `oauth_token_file` path and stays unchanged.
"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path
from typing import Any

import pytest

from bureau.exceptions import InvalidRequestError
from bureau.models import RuntimeId
from bureau.providers.base import SpawnSpec
from bureau.providers.claude_cli import ClaudeCliProvider, build_claude_env
from bureau.providers.credentials import HostFileCredentialProvider


def _token_file(tmp_path: Path, text: str, mode: int = 0o600) -> Path:
    path = tmp_path / "oauth.token"
    path.write_text(text, encoding="utf-8")
    os.chmod(path, mode)
    return path


class _OfferingProvider:
    def __init__(self, env: dict[str, str]) -> None:
        self._env = env

    def runtime_env(self, runtime: RuntimeId) -> dict[str, str]:
        return dict(self._env)


def test_0600_regular_file_supplies_the_claude_token(tmp_path: Path) -> None:
    creds = HostFileCredentialProvider(_token_file(tmp_path, "tok_atlas_1\n"))
    assert creds.runtime_env("claude") == {"CLAUDE_CODE_OAUTH_TOKEN": "tok_atlas_1"}
    assert creds.runtime_env("openai") == {}


def test_non_0600_file_is_refused(tmp_path: Path) -> None:
    creds = HostFileCredentialProvider(_token_file(tmp_path, "tok_atlas_1\n", 0o644))
    with pytest.raises(InvalidRequestError, match="permissions must be 0600"):
        creds.runtime_env("claude")


def test_symlink_is_refused(tmp_path: Path) -> None:
    target = _token_file(tmp_path, "tok_atlas_1\n")
    link = tmp_path / "oauth.link"
    link.symlink_to(target)
    with pytest.raises(InvalidRequestError, match="must not be a symlink"):
        HostFileCredentialProvider(link).runtime_env("claude")


def test_no_file_configured_returns_nothing() -> None:
    assert HostFileCredentialProvider().runtime_env("claude") == {}


def test_token_is_reread_on_every_call(tmp_path: Path) -> None:
    path = _token_file(tmp_path, "tok_before\n")
    creds = HostFileCredentialProvider(path)
    assert build_claude_env({}, isolated=False, credentials=creds)[
        "CLAUDE_CODE_OAUTH_TOKEN"
    ] == "tok_before"
    path.write_text("tok_after\n", encoding="utf-8")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert build_claude_env({}, isolated=False, credentials=creds)[
        "CLAUDE_CODE_OAUTH_TOKEN"
    ] == "tok_after"


@pytest.mark.parametrize(
    "offered",
    [
        {"ANTHROPIC_API_KEY": "sk-ant-never"},
        {"CLAUDE_CODE_OAUTH_TOKEN": "tok_ok", "ANTHROPIC_API_KEY": "sk-ant-never"},
        {"DATABASE_URL": "postgresql://atlas.invalid/db"},
    ],
)
def test_provider_keys_outside_the_allowlist_are_refused(offered: dict[str, str]) -> None:
    with pytest.raises(InvalidRequestError, match="outside the allowlist"):
        build_claude_env(
            {"PATH": "/usr/bin"}, isolated=True, credentials=_OfferingProvider(offered)
        )


def test_provider_token_lands_after_the_allowlist_filter() -> None:
    env = build_claude_env(
        {"ANTHROPIC_API_KEY": "sk-ant-strip", "CLAUDE_CODE_OAUTH_TOKEN": "tok_host", "PATH": "/b"},
        isolated=False,
        credentials=_OfferingProvider({"CLAUDE_CODE_OAUTH_TOKEN": "tok_seam"}),
    )
    assert env == {"PATH": "/b", "CLAUDE_CODE_OAUTH_TOKEN": "tok_seam"}


def test_oauth_token_file_and_credentials_together_are_refused(tmp_path: Path) -> None:
    path = _token_file(tmp_path, "tok_atlas_1\n")
    creds = HostFileCredentialProvider(path)
    with pytest.raises(InvalidRequestError, match="not both"):
        build_claude_env({}, isolated=False, oauth_token_file=path, credentials=creds)
    with pytest.raises(InvalidRequestError, match="not both"):
        ClaudeCliProvider(oauth_token_file=path, credentials=creds)


@pytest.mark.parametrize("via", ["oauth_token_file", "credentials"])
def test_cli_provider_reads_the_token_on_each_spawn(
    via: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _token_file(tmp_path, "tok_spawn_1\n")
    seen: list[str] = []

    class _FakePopen:
        returncode = 0
        pid = 0

        def __init__(self, argv: list[str], **kwargs: Any) -> None:
            seen.append(kwargs["env"]["CLAUDE_CODE_OAUTH_TOKEN"])

        def communicate(self, input: str, timeout: float) -> tuple[str, str]:
            return '{"result": "ok"}', ""

    monkeypatch.setattr(subprocess, "Popen", _FakePopen)
    provider = (
        ClaudeCliProvider(base_env={}, oauth_token_file=path)
        if via == "oauth_token_file"
        else ClaudeCliProvider(base_env={}, credentials=HostFileCredentialProvider(path))
    )
    spec = SpawnSpec(
        run_id=1,
        role="coder",
        host="claude",
        configured_model="sonnet",
        actual_model="sonnet",
        attempt_no=1,
        prompt="Add multiply(a, b).",
        cwd=tmp_path,
    )
    assert provider.invoke(spec).status == "complete"
    path.write_text("tok_spawn_2\n", encoding="utf-8")
    assert provider.invoke(spec).status == "complete"
    assert seen == ["tok_spawn_1", "tok_spawn_2"]
