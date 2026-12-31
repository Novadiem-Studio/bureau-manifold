"""The model id the provider reports, read from the CLI JSON envelope (AC-17, issue #35).

Parser cases run over invented envelopes. The four `invoke` cases run `ClaudeCliProvider`
against a `tmp_path` fake CLI script (the one named exception to stub providers); no real
`claude` binary is resolved, and no credential is read.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from bureau.models import TokenUsage
from bureau.providers.base import GuaranteedSpawnRunner, ProviderResult, SpawnSpec
from bureau.providers.claude_cli import (
    ClaudeCliProvider,
    build_claude_argv,
    parse_claude_json_envelope,
    reported_model_from_envelope,
)
from bureau.rules.routing import MODEL_ID_RE

ALPHA = "model-alpha-7"
BETA = "model-beta-2"


def _usage(
    inp: int = 0, out: int = 0, cache_read: int = 0, cache_create: int = 0
) -> dict[str, int]:
    return {
        "inputTokens": inp,
        "outputTokens": out,
        "cacheReadInputTokens": cache_read,
        "cacheCreationInputTokens": cache_create,
    }


def _envelope(model_usage: Any, **extra: Any) -> str:
    payload: dict[str, Any] = {
        "type": "result",
        "result": "done",
        "is_error": False,
        "num_turns": 2,
        "usage": {"input_tokens": 10, "output_tokens": 5},
        "modelUsage": model_usage,
    }
    payload.update(extra)
    return json.dumps(payload)


def _spec(tmp_path: Path, *, actual_model: str = "opus") -> SpawnSpec:
    return SpawnSpec(
        run_id=1,
        role="systemsmith",
        host="claude",
        configured_model="opus",
        actual_model=actual_model,
        attempt_no=1,
        prompt="Build step",
        cwd=tmp_path,
        timeout_seconds=30.0,
    )


# --- parser -------------------------------------------------------------------------------


def test_one_key_gives_that_id() -> None:
    assert reported_model_from_envelope(_envelope({ALPHA: _usage(100, 20)})) == ALPHA


def test_largest_token_sum_wins() -> None:
    envelope = _envelope({ALPHA: _usage(10, 5), BETA: _usage(1, 1, cache_read=500)})
    assert reported_model_from_envelope(envelope) == BETA


def test_every_token_field_counts_toward_the_sum() -> None:
    envelope = _envelope({ALPHA: _usage(10, 10, 10, 10), BETA: _usage(0, 0, 0, 39)})
    assert reported_model_from_envelope(envelope) == ALPHA
    envelope = _envelope({ALPHA: _usage(10, 10, 10, 10), BETA: _usage(0, 0, 0, 41)})
    assert reported_model_from_envelope(envelope) == BETA


def test_tie_goes_to_the_lexically_smallest_key() -> None:
    envelope = _envelope({BETA: _usage(50, 50), ALPHA: _usage(60, 40)})
    assert reported_model_from_envelope(envelope) == ALPHA
    envelope = _envelope({ALPHA: _usage(60, 40), BETA: _usage(50, 50)})
    assert reported_model_from_envelope(envelope) == ALPHA


def test_missing_token_fields_count_as_zero() -> None:
    envelope = _envelope({ALPHA: {"outputTokens": 3}, BETA: {}})
    assert reported_model_from_envelope(envelope) == ALPHA


@pytest.mark.parametrize(
    "stdout_text",
    [
        "",
        "not json at all",
        json.dumps(["modelUsage"]),
        json.dumps({"type": "result", "result": "done"}),
        _envelope(None),
        _envelope([ALPHA]),
        _envelope(ALPHA),
        _envelope({}),
    ],
    ids=["empty", "not-json", "not-object", "missing", "null", "list", "string", "empty-object"],
)
def test_missing_or_non_object_model_usage_gives_none(stdout_text: str) -> None:
    assert reported_model_from_envelope(stdout_text) is None


@pytest.mark.parametrize(
    "bad_key",
    [
        "",
        "-model-alpha-7",
        "model alpha",
        "model-alpha-7\n",
        "model;drop",
        "m" * 129,
    ],
    ids=["empty", "leading-dash", "space", "trailing-newline", "semicolon", "129-chars"],
)
def test_a_key_failing_the_id_pattern_gives_none(bad_key: str) -> None:
    assert reported_model_from_envelope(_envelope({bad_key: _usage(5, 5)})) is None
    # Any bad key spoils the whole object, even one that would not win.
    mixed = _envelope({ALPHA: _usage(500, 500), bad_key: _usage(1, 1)})
    assert reported_model_from_envelope(mixed) is None


def test_id_pattern_boundaries() -> None:
    assert MODEL_ID_RE.fullmatch("m" * 128) is not None
    assert MODEL_ID_RE.fullmatch("m" * 129) is None
    longest = "m" * 128
    assert reported_model_from_envelope(_envelope({longest: _usage(1)})) == longest
    for valid in ("a", "vendor/model-1.5:latest", "model@2026-12-01", "Model_X"):
        assert reported_model_from_envelope(_envelope({valid: _usage(1)})) == valid


@pytest.mark.parametrize(
    "bad_value",
    [None, 7, "lots", [1, 2], {"inputTokens": "10"}, {"inputTokens": -1}, {"inputTokens": True}],
    ids=["null", "int", "string", "list", "string-count", "negative", "bool"],
)
def test_malformed_usage_value_gives_none_without_raising(bad_value: Any) -> None:
    assert reported_model_from_envelope(_envelope({ALPHA: bad_value})) is None


@pytest.mark.parametrize("wrapped", [False, True], ids=["top-level", "inside-model-usage"])
def test_nesting_past_the_recursion_limit_gives_none(wrapped: bool) -> None:
    depth = sys.getrecursionlimit() * 10
    deep = "[" * depth + "]" * depth
    text = '{"modelUsage": ' + deep + "}" if wrapped else deep
    assert reported_model_from_envelope(text) is None


def test_parse_envelope_is_unchanged_by_model_usage() -> None:
    text, usage, is_error = parse_claude_json_envelope(_envelope({ALPHA: _usage(100, 20)}))
    assert (text, is_error) == ("done", False)
    assert (usage.turns, usage.input_tokens, usage.output_tokens) == (2, 10, 5)


# --- the runner stores only a valid reported id (D-12) -------------------------------------


@pytest.mark.parametrize(
    ("reported", "stored"),
    [
        (ALPHA, ALPHA),
        (None, None),
        ("", None),
        ("   ", None),
        ("a\x00b", None),
        ("model-alpha-7\n", None),
        ("m" * 129, None),
    ],
    ids=["valid", "none", "empty", "whitespace", "nul", "trailing-newline", "129-chars"],
)
def test_runner_passes_only_a_valid_reported_id(
    tmp_path: Path, reported: str | None, stored: str | None
) -> None:
    store = Mock()
    provider = Mock()
    usage = TokenUsage(turns=1, input_tokens=4)
    provider.invoke.return_value = ProviderResult(
        status="complete", output_text="done", usage=usage, reported_model=reported
    )

    GuaranteedSpawnRunner(store, provider).execute(_spec(tmp_path))

    store.finish_spawn.assert_called_once_with(
        store.start_spawn.return_value.id, status="complete", usage=usage, actual_model=stored
    )


def test_argv_still_passes_the_routed_alias(tmp_path: Path) -> None:
    argv = build_claude_argv("claude-fake", _spec(tmp_path, actual_model="opus"))
    assert argv[argv.index("--model") + 1] == "opus"
    assert ALPHA not in argv


# --- invoke against a fake CLI script -------------------------------------------------------


def _fake_cli(tmp_path: Path, stdout_text: str, *, exit_code: int = 0, sleep: float = 0.0) -> Path:
    fake_cli = tmp_path / "fake_claude.py"
    fake_cli.write_text(
        f"#!{sys.executable}\n"
        "import sys, time\n"
        "sys.stdin.read()\n"
        f"time.sleep({sleep!r})\n"
        f"sys.stdout.write({stdout_text!r})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    fake_cli.chmod(0o755)
    return fake_cli


def test_invoke_complete_reports_the_model(tmp_path: Path) -> None:
    fake_cli = _fake_cli(tmp_path, _envelope({ALPHA: _usage(100, 20), BETA: _usage(3, 1)}))
    result = ClaudeCliProvider(claude_bin=str(fake_cli)).invoke(_spec(tmp_path))
    assert result.status == "complete"
    assert result.output_text == "done"
    assert result.reported_model == ALPHA


def test_invoke_failed_still_reports_the_model(tmp_path: Path) -> None:
    fake_cli = _fake_cli(
        tmp_path, _envelope({BETA: _usage(40, 2)}, is_error=True, result="boom"), exit_code=1
    )
    result = ClaudeCliProvider(claude_bin=str(fake_cli)).invoke(_spec(tmp_path))
    assert result.status == "failed"
    assert result.reported_model == BETA


def test_invoke_envelope_without_model_usage_reports_no_model(tmp_path: Path) -> None:
    envelope = json.dumps(
        {
            "type": "result",
            "result": "done",
            "is_error": False,
            "num_turns": 2,
            "usage": {"input_tokens": 10, "output_tokens": 5},
        }
    )
    fake_cli = _fake_cli(tmp_path, envelope)
    result = ClaudeCliProvider(claude_bin=str(fake_cli)).invoke(_spec(tmp_path))
    assert result.status == "complete"
    assert result.output_text == "done"
    assert result.reported_model is None


def test_invoke_timeout_reports_no_model(tmp_path: Path) -> None:
    fake_cli = _fake_cli(tmp_path, _envelope({ALPHA: _usage(100, 20)}), sleep=30.0)
    spec = SpawnSpec(
        run_id=1,
        role="systemsmith",
        host="claude",
        configured_model="opus",
        actual_model="opus",
        attempt_no=1,
        prompt="Build step",
        cwd=tmp_path,
        timeout_seconds=0.5,
    )
    result = ClaudeCliProvider(claude_bin=str(fake_cli)).invoke(spec)
    assert result.status == "timed_out"
    assert result.reported_model is None
