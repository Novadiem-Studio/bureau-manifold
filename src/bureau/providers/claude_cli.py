"""Claude Code headless CLI adapter (`claude -p --output-format json`).

Enforces:
- Subscription-mode hygiene: strips `ANTHROPIC_API_KEY` so CLI spawns never silently hit metered
  billing.
- Cold-review hygiene (`spec.isolated=True`): sets `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`,
  `--setting-sources ""`, `--strict-mcp-config`, `--no-session-persistence`, and `--tools Read`.
- Headless coder hygiene (`not spec.isolated and not spec.read_only`): passes
  `--permission-mode acceptEdits` and `--allowedTools Read Edit Write Glob Grep Bash`.
- Warm read-only producer hygiene (`spec.read_only and not spec.isolated`): `--setting-sources ""`,
  `--strict-mcp-config` and `--tools Read Glob Grep`, with no write, edit or shell tool.
- Process-group cleanup: launches child in `start_new_session=True` and kills the process group
  (`os.killpg`) on timeout or signal interruption so orphaned subprocesses never leak.
- Model credentials from a `CredentialProvider` (default: the `0600`, `O_NOFOLLOW` token file in
  `credentials.py`), read on every spawn so rotation works; only `CLAUDE_CODE_OAUTH_TOKEN` is
  accepted from it.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import time
from pathlib import Path
from typing import Any

from bureau.exceptions import InvalidRequestError
from bureau.models import TokenUsage
from bureau.providers.base import ProviderResult, SpawnSpec
from bureau.providers.credentials import (
    CredentialProvider,
    HostFileCredentialProvider,
)
from bureau.rules.routing import MODEL_ID_RE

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


# The only keys a CredentialProvider may add for the claude runtime. ANTHROPIC_API_KEY is never
# one of them: CLI spawns run on the host subscription token, never metered API billing.
CLAUDE_CREDENTIAL_KEYS = frozenset({"CLAUDE_CODE_OAUTH_TOKEN"})


def build_claude_env(
    base_env: dict[str, str] | None = None,
    *,
    isolated: bool,
    oauth_token_file: Path | None = None,
    credentials: CredentialProvider | None = None,
) -> dict[str, str]:
    """Build allowlisted child environment so worker DB/GitHub/API secrets never leak."""
    if oauth_token_file is not None and credentials is not None:
        raise InvalidRequestError("pass oauth_token_file or credentials, not both")
    if oauth_token_file is not None:
        credentials = HostFileCredentialProvider(oauth_token_file)
    source = os.environ if base_env is None else base_env
    env = {k: v for k, v in source.items() if k in ALLOWED_CLAUDE_ENV_KEYS}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    if isolated:
        env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    if credentials is not None:
        # Merged after the allowlist filter, so the provider's keys are checked here instead.
        supplied = credentials.runtime_env("claude")
        if not set(supplied) <= CLAUDE_CREDENTIAL_KEYS:
            raise InvalidRequestError("credential provider returned a key outside the allowlist")
        env.update(supplied)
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
    if spec.read_only and not spec.isolated:
        # Warm read-only planning producer: cwd is the detached checkout, so no `--add-dir`.
        # Residual exposure: context the CLI loads outside these flags (such as a checkout
        # `CLAUDE.md`) can still reach the producer, which holds no write, edit or shell tool.
        # CLI auto-memory also stays on here: `build_claude_env` sets
        # `CLAUDE_CODE_DISABLE_AUTO_MEMORY` only for isolated spawns.
        argv.extend(
            ["--setting-sources", "", "--strict-mcp-config", "--tools", "Read", "Glob", "Grep"]
        )
    elif spec.read_only or spec.isolated:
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


_MODEL_USAGE_TOKEN_KEYS = (
    "inputTokens",
    "outputTokens",
    "cacheReadInputTokens",
    "cacheCreationInputTokens",
)


def reported_model_from_envelope(stdout_text: str) -> str | None:
    """The model id the CLI reports in the envelope's `modelUsage`, or `None`.

    The key with the largest token sum wins; ties go to the lexically smallest key. Anything
    malformed (not JSON, no `modelUsage` object, an empty one, a key failing `MODEL_ID_RE`, a
    value that is not an object or a token count that is not a non-negative integer) gives `None`.
    Never raises: `invoke` calls it on finished spawns. Nesting deep enough to exhaust the
    parser's recursion limit gives `None` too.
    """
    try:
        payload: Any = json.loads(stdout_text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(payload, dict):
        return None
    model_usage = payload.get("modelUsage")
    if not isinstance(model_usage, dict) or not model_usage:
        return None
    totals: list[tuple[int, str]] = []
    for key, value in model_usage.items():
        if not isinstance(key, str) or MODEL_ID_RE.fullmatch(key) is None:
            return None
        if not isinstance(value, dict):
            return None
        total = 0
        for token_key in _MODEL_USAGE_TOKEN_KEYS:
            count = value.get(token_key, 0)
            if not isinstance(count, int) or isinstance(count, bool) or count < 0:
                return None
            total += count
        totals.append((-total, key))
    return min(totals)[1]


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
        credentials: CredentialProvider | None = None,
    ) -> None:
        if oauth_token_file is not None and credentials is not None:
            raise InvalidRequestError("pass oauth_token_file or credentials, not both")
        self._claude_bin = claude_bin
        self._credentials = (
            HostFileCredentialProvider(oauth_token_file)
            if oauth_token_file is not None
            else credentials
        )
        self._base_env = base_env

    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        env = build_claude_env(
            self._base_env,
            isolated=spec.isolated,
            credentials=self._credentials,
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
        reported_model = reported_model_from_envelope(stdout_text)
        if proc.returncode != 0 or is_error:
            return ProviderResult(
                status="failed",
                output_text=result_text,
                usage=usage,
                error_detail=(stderr_text.strip() or result_text or f"exit {proc.returncode}"),
                reported_model=reported_model,
            )
        return ProviderResult(
            status="complete",
            output_text=result_text,
            usage=usage,
            reported_model=reported_model,
        )
