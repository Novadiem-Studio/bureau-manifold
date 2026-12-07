"""Claude Code headless CLI adapter (`claude -p --output-format json`).

Enforces:
- Subscription-mode hygiene: strips `ANTHROPIC_API_KEY` so CLI spawns never silently hit metered
  billing.
- Cold-review hygiene (`spec.isolated=True`): sets `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`,
  `--setting-sources ""`, `--strict-mcp-config`, `--no-session-persistence`, and `--tools Read`.
- Headless coder hygiene (`not spec.isolated and not spec.read_only`): passes
  `--permission-mode acceptEdits` and `--allowedTools Read Edit Write Glob Grep Bash`.
- Process-group cleanup: launches child in `start_new_session=True` and kills the process group
  (`os.killpg`) on timeout or signal interruption so orphaned subprocesses never leak.
- Optional per-spawn credential rotation opened with `O_RDONLY | O_NOFOLLOW` + `fstat` (`0600`).
"""

from __future__ import annotations

import errno
import json
import os
import signal
import stat
import subprocess
import time
from pathlib import Path
from typing import Any

from bureau.exceptions import InvalidRequestError
from bureau.models import TokenUsage
from bureau.providers.base import ProviderResult, SpawnSpec

ALLOWED_CLAUDE_ENV_KEYS = frozenset(
    {
        "PATH",
        "HOME",
        "TMPDIR",
        "LANG",
        "LC_ALL",
        "USER",
        "LOGNAME",
        "XDG_CONFIG_HOME",
        "CLAUDE_CONFIG_DIR",
        "CLAUDE_CODE_OAUTH_TOKEN",
    }
)


def _read_secret_file_0600(path: Path) -> str:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise InvalidRequestError("oauth token path must not be a symlink") from exc
        raise InvalidRequestError("cannot open oauth token file") from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InvalidRequestError("oauth token path must be a regular file")
        if (st.st_mode & 0o777) != 0o600:
            raise InvalidRequestError("oauth token file permissions must be 0600")
        raw = os.read(fd, 16_384)
    finally:
        os.close(fd)

    token = raw.decode("utf-8").strip()
    if not token:
        raise InvalidRequestError("oauth token file is empty")
    return token


def build_claude_env(
    base_env: dict[str, str] | None = None,
    *,
    isolated: bool,
    oauth_token_file: Path | None = None,
) -> dict[str, str]:
    """Build allowlisted child environment so worker DB/GitHub/API secrets never leak."""
    source = os.environ if base_env is None else base_env
    env = {k: v for k, v in source.items() if k in ALLOWED_CLAUDE_ENV_KEYS}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    if isolated:
        env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    if oauth_token_file is not None:
        env["CLAUDE_CODE_OAUTH_TOKEN"] = _read_secret_file_0600(oauth_token_file)
    return env


def build_claude_argv(claude_bin: str, spec: SpawnSpec) -> list[str]:
    argv = [
        claude_bin,
        "-p",
        "--output-format",
        "json",
        "--model",
        spec.actual_model,
        "--no-session-persistence",
    ]
    if spec.json_schema is not None:
        argv.extend(["--json-schema", spec.json_schema])
    if spec.isolated:
        argv.extend(
            [
                "--setting-sources",
                "",
                "--strict-mcp-config",
                "--add-dir",
                str(spec.cwd),
            ]
        )
    if spec.read_only or spec.isolated:
        argv.extend(["--tools", "Read"])
    else:
        argv.extend(
            [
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
        )
    return argv


def parse_claude_json_envelope(stdout_text: str) -> tuple[str, TokenUsage, bool]:
    """Extract `(result_text, TokenUsage, is_error)` from `claude --output-format json`."""
    try:
        payload: Any = json.loads(stdout_text)
    except ValueError:
        return stdout_text.strip(), TokenUsage(), False

    if not isinstance(payload, dict):
        return stdout_text.strip(), TokenUsage(), False

    result_text = str(payload.get("result") or "")
    is_error = bool(payload.get("is_error", False))
    turns = int(payload.get("num_turns") or 0)
    usage_obj = payload.get("usage")
    if isinstance(usage_obj, dict):
        usage = TokenUsage(
            turns=turns,
            input_tokens=int(usage_obj.get("input_tokens") or 0),
            cache_create_tokens=int(usage_obj.get("cache_creation_input_tokens") or 0),
            cache_read_tokens=int(usage_obj.get("cache_read_input_tokens") or 0),
            output_tokens=int(usage_obj.get("output_tokens") or 0),
            advisor_tokens=int(usage_obj.get("advisor_tokens") or 0),
        )
    else:
        usage = TokenUsage(turns=turns)
    return result_text, usage, is_error


def _kill_process_group(pgid: int) -> None:
    try:
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return
    time.sleep(0.05)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        return


class ClaudeCliProvider:
    def __init__(
        self,
        *,
        claude_bin: str = "claude",
        oauth_token_file: Path | None = None,
        base_env: dict[str, str] | None = None,
    ) -> None:
        self._claude_bin = claude_bin
        self._oauth_token_file = oauth_token_file
        self._base_env = base_env

    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        env = build_claude_env(
            self._base_env,
            isolated=spec.isolated,
            oauth_token_file=self._oauth_token_file,
        )
        argv = build_claude_argv(self._claude_bin, spec)

        proc = subprocess.Popen(
            argv,
            cwd=str(spec.cwd),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        try:
            stdout_text, stderr_text = proc.communicate(
                input=spec.prompt, timeout=spec.timeout_seconds
            )
        except subprocess.TimeoutExpired:
            _kill_process_group(proc.pid)
            proc.wait(timeout=5)
            return ProviderResult(
                status="timed_out",
                output_text="",
                usage=TokenUsage(),
                error_detail="claude subprocess timed out",
            )
        except BaseException:
            _kill_process_group(proc.pid)
            proc.wait(timeout=5)
            raise

        result_text, usage, is_error = parse_claude_json_envelope(stdout_text)
        if proc.returncode != 0 or is_error:
            return ProviderResult(
                status="failed",
                output_text=result_text,
                usage=usage,
                error_detail=(stderr_text.strip() or result_text or f"exit {proc.returncode}"),
            )
        return ProviderResult(
            status="complete",
            output_text=result_text,
            usage=usage,
        )
