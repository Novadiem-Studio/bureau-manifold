"""Pure rules for the `bug-fix` workflow's repro stage (run-local R-7, D-7, AC-9).

The Analizer's repro reply schema and strict parser, the `repro.md` render and its exact
round-trip parse, the repro prompt builder, the red rule (`repro_refusal_reason` / `is_red`),
the `red_green.md` evidence composer and the coder's repro context. No I/O; parsers raise
`ProducerOutputError`, which the driver treats as bounded rework.
"""

from __future__ import annotations

import json
import re
from typing import Annotated, Final

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from bureau.exceptions import ProducerOutputError

REPRO_GATE_NAME: Final = "repro"

MAX_COMMAND_CHARS: Final = 4000
MAX_EXPECTED_FAILURE_CHARS: Final = 2000
MAX_NOTES_CHARS: Final = 4000

REPRO_JSON_SCHEMA: Final[str] = json.dumps(
    {
        "type": "object",
        "additionalProperties": False,
        "required": ["command", "expected_failure", "notes"],
        "properties": {
            "command": {"type": "string", "minLength": 1, "maxLength": MAX_COMMAND_CHARS},
            "expected_failure": {
                "type": "string",
                "minLength": 1,
                "maxLength": MAX_EXPECTED_FAILURE_CHARS,
            },
            "notes": {"type": "string", "minLength": 0, "maxLength": MAX_NOTES_CHARS},
        },
    },
    separators=(",", ":"),
)


class ReproSpec(BaseModel):
    """The Analizer's repro: the shell command, the failure it must show, free notes."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    command: Annotated[str, Field(min_length=1, max_length=MAX_COMMAND_CHARS)]
    expected_failure: Annotated[str, Field(min_length=1, max_length=MAX_EXPECTED_FAILURE_CHARS)]
    notes: Annotated[str, Field(max_length=MAX_NOTES_CHARS)]


# shortcut: a local copy of the planning parsers' fence rule (`rules.planning._FENCE_RE` is
# private); share one public helper if a fourth parser needs it.
_REPLY_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*\n(.*?)\n\s*```\s*$", re.DOTALL)

# Fixed messages only: they become rework notes, so they never carry the reply or pydantic text.
_VALIDATION_MESSAGES: Final[dict[str, str]] = {
    "missing": "is missing a required key",
    "extra_forbidden": "has a key outside the schema",
    "string_too_short": "has an empty text field",
    "string_too_long": "has a text field over its length limit",
    "string_type": "has a text field that is not a string",
    "model_type": "is not a JSON object",
}


def _validated(decoded: object, source: str) -> ReproSpec:
    try:
        spec = ReproSpec.model_validate(decoded)
    except ValidationError as exc:
        kind = exc.errors()[0]["type"]
        detail = _VALIDATION_MESSAGES.get(kind, "failed schema validation")
        raise ProducerOutputError(f"{source} {detail}") from exc
    for key in ("command", "expected_failure", "notes"):
        if "\x00" in getattr(spec, key):
            raise ProducerOutputError(f"{source} `{key}` holds a NUL character")
    for key in ("command", "expected_failure"):
        if not getattr(spec, key).strip():
            raise ProducerOutputError(f"{source} `{key}` is blank")
    return spec


def parse_repro_reply(text: str) -> ReproSpec:
    """The Analizer's JSON reply (optionally fenced) as a `ReproSpec`; `notes` is required but
    may be empty. NUL anywhere is refused, including one decoded from `\\u0000`."""
    if "\x00" in text:
        raise ProducerOutputError("analizer reply holds a NUL character")
    match = _REPLY_FENCE_RE.match(text)
    cleaned = match.group(1) if match is not None else text
    try:
        decoded = json.loads(cleaned)
    except (ValueError, RecursionError) as exc:
        # Deep nesting makes the decoder raise RecursionError, which is not a ValueError.
        raise ProducerOutputError("analizer reply is not valid JSON") from exc
    return _validated(decoded, "analizer reply")


def _fence(content: str) -> str:
    """Backticks one longer than the longest backtick run in `content`, at least three, so no
    text inside can close the block."""
    longest = max((len(run) for run in re.findall(r"`+", content)), default=0)
    return "`" * max(3, longest + 1)


def _fenced(content: str) -> str:
    fence = _fence(content)
    return f"{fence}\n{content}\n{fence}"


def render_repro_md(spec: ReproSpec) -> str:
    return (
        "# Repro\n"
        "\n"
        "Command:\n"
        f"{_fenced(spec.command)}\n"
        "\n"
        "Expected failure:\n"
        f"{_fenced(spec.expected_failure)}\n"
        "\n"
        "Notes:\n"
        f"{_fenced(spec.notes)}\n"
    )


_REPRO_MD_RE = re.compile(
    r"\A# Repro\n\n"
    r"Command:\n(?P<f1>`{3,})\n(?P<command>.*?)\n(?P=f1)\n\n"
    r"Expected failure:\n(?P<f2>`{3,})\n(?P<expected>.*?)\n(?P=f2)\n\n"
    r"Notes:\n(?P<f3>`{3,})\n(?P<notes>.*?)\n(?P=f3)\n\Z",
    re.DOTALL,
)


def parse_repro_md(text: str) -> ReproSpec:
    """The inverse of `render_repro_md`: any text it did not render exactly is refused."""
    match = _REPRO_MD_RE.match(text)
    if match is None:
        raise ProducerOutputError("repro.md is not in the rendered form")
    spec = _validated(
        {
            "command": match.group("command"),
            "expected_failure": match.group("expected"),
            "notes": match.group("notes"),
        },
        "repro.md",
    )
    # The fences must be the ones `render_repro_md` picks, so the round trip is exact.
    if render_repro_md(spec) != text:
        raise ProducerOutputError("repro.md is not in the rendered form")
    return spec


def build_repro_prompt(title: str, brief: str | None, feedback: str) -> str:
    brief_text = brief if brief is not None and brief.strip() else title
    notes = feedback if feedback.strip() else "None: this is the first round."
    return "\n".join(
        [
            "You are Analizer 2000. Before anyone fixes the bug below, write ONE shell command"
            " that reproduces it at the current commit.",
            "Your working directory is the repository at that commit. You can explore it with"
            " Read, Glob and Grep; do not write, move or delete any file and do not commit: the"
            " worker checks the tree after your turn and fails the run if it changed.",
            "The worker runs your command with `/bin/sh -c` from the repository root, in a"
            " scrubbed environment with a timeout. It must FAIL now the way the bug fails: a test"
            " or assertion failure with a non-zero exit. These do not count as a reproduction: a"
            " pass (exit 0), a timeout, a command that cannot run (exit 126 or 127), a signal kill,"
            " or a pytest collection, usage, missing-file, import or internal error. You cannot"
            " write a new test, so name only tests that already exist, or assert inline (for"
            " example `python -c`). The command must not write files. After the fix the same"
            " command must pass.",
            "",
            f"=== run title ===\n{title}\n",
            f"=== brief ===\n{brief_text.rstrip()}\n",
            f"=== rework notes ===\n{notes.rstrip()}\n",
            "=== reply ===\nReturn ONLY a single JSON object (no prose) with exactly these keys:"
            " `command` (the shell command, 1 to 4000 characters), `expected_failure` (the"
            " failure its output must show, 1 to 2000 characters) and `notes` (anything the"
            " fixer should know, at most 4000 characters, may be empty).\n",
        ]
    )


# pytest 9.1.1 (pinned in uv.lock) prints these for exit codes 2..5 (`_pytest/main.py`,
# `_pytest/terminal.py`, and the usage and conftest-import errors of `_pytest/config/`).
# Case-sensitive substrings.
NOT_RED_LOG_MARKERS: Final[tuple[str, ...]] = (
    "file or directory not found: ",
    "module or package not found: ",
    "ERROR: not found: ",
    "ERROR collecting ",
    " during collection",
    "no tests ran",
    "INTERNALERROR> ",
    "ERROR: usage: ",
    "ImportError while loading conftest ",
)

REASON_PASSED: Final = "passed"
REASON_TIMED_OUT: Final = "timed out"
REASON_COULD_NOT_RUN: Final = "command could not run"
REASON_SIGNAL: Final = "killed by signal"
REASON_MARKER: Final = "collection, usage or import error"


def repro_refusal_reason(exit_code: int, log_text: str) -> str | None:
    """`None` when the run is a red reproduction, else the one fixed reason it is not.

    shortcut: markers are matched on the stored `log_text`, which `run_gate_command` cuts to its
    first 32,000 characters, so a marker printed after that is missed and the run counts red;
    upgrade when a real run shows it (D-7).
    """
    if exit_code == 0:
        return REASON_PASSED
    if exit_code == 124:
        return REASON_TIMED_OUT
    if exit_code in (126, 127):
        return REASON_COULD_NOT_RUN
    if exit_code >= 128 or exit_code < 0:
        return REASON_SIGNAL
    if any(marker in log_text for marker in NOT_RED_LOG_MARKERS):
        return REASON_MARKER
    return None


def is_red(exit_code: int, log_text: str) -> bool:
    return repro_refusal_reason(exit_code, log_text) is None


RED_GREEN_LOG_TAIL: Final = 4000


def compose_red_green_md(
    *,
    command: str,
    expected_failure: str,
    red_sha: str,
    red_exit: int,
    red_log: str,
    green_sha: str,
    green_exit: int,
    green_log: str,
) -> str:
    """`red_green.md` for the cold reviewer, byte-exact per D-7."""
    red_tail = red_log[-RED_GREEN_LOG_TAIL:]
    green_tail = green_log[-RED_GREEN_LOG_TAIL:]
    return (
        "# Repro evidence\n"
        "\n"
        f"Expected failure: {expected_failure}\n"
        "\n"
        "Command:\n"
        f"{_fenced(command)}\n"
        "\n"
        "## Red (before fix)\n"
        f"Commit: {red_sha}\n"
        f"Exit: {red_exit}\n"
        "Log tail:\n"
        f"{_fenced(red_tail)}\n"
        "\n"
        "## Green (after fix)\n"
        f"Commit: {green_sha}\n"
        f"Exit: {green_exit}\n"
        "Log tail:\n"
        f"{_fenced(green_tail)}\n"
    )


def coder_repro_context(repro_md: str) -> str:
    """The section the coder pass appends to its prompt (`extra_context`)."""
    return (
        "=== repro ===\n"
        "The command in `repro.md` below reproduces the bug: it fails at the starting commit."
        " Fix the bug and add a regression test that covers it. After your commit the worker"
        " runs this exact command again and it must exit 0. Do not change or work around the"
        " repro.\n"
        f"<<<BEGIN repro.md>>>\n{repro_md}\n<<<END repro.md>>>\n"
    )
