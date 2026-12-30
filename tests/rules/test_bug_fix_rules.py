"""Pure `bug-fix` rules: the repro reply parser, `repro.md` round trip, the red rule and the
`red_green.md` evidence (run-local AC-9, AC-10, D-7)."""

from __future__ import annotations

import json

import pytest

from bureau.exceptions import ProducerOutputError
from bureau.rules.bug_fix import (
    NOT_RED_LOG_MARKERS,
    RED_GREEN_LOG_TAIL,
    REPRO_GATE_NAME,
    REPRO_JSON_SCHEMA,
    ReproSpec,
    build_repro_prompt,
    coder_repro_context,
    compose_red_green_md,
    is_red,
    parse_repro_md,
    parse_repro_reply,
    render_repro_md,
    repro_refusal_reason,
)

CMD = "uv run pytest tests/test_atlas_reports.py::test_summary_totals -x"
EXPECTED = "AssertionError: summary total 41 != 42"


def _reply(**overrides: object) -> str:
    body: dict[str, object] = {"command": CMD, "expected_failure": EXPECTED, "notes": ""}
    body.update(overrides)
    return json.dumps(body)


# --- schema and parser ------------------------------------------------------------------------


def test_gate_name_and_schema_shape() -> None:
    assert REPRO_GATE_NAME == "repro"
    schema = json.loads(REPRO_JSON_SCHEMA)
    assert schema["additionalProperties"] is False
    assert schema["required"] == ["command", "expected_failure", "notes"]
    props = schema["properties"]
    assert (props["command"]["minLength"], props["command"]["maxLength"]) == (1, 4000)
    assert (props["expected_failure"]["minLength"], props["expected_failure"]["maxLength"]) == (
        1,
        2000,
    )
    assert (props["notes"]["minLength"], props["notes"]["maxLength"]) == (0, 4000)


def test_parser_accepts_a_plain_and_a_fenced_reply() -> None:
    note = "Totals skip the last row."
    spec = parse_repro_reply(_reply(notes=note))
    assert spec == ReproSpec(command=CMD, expected_failure=EXPECTED, notes=note)
    fenced = f"```json\n{_reply()}\n```"
    assert parse_repro_reply(fenced) == ReproSpec(command=CMD, expected_failure=EXPECTED, notes="")


def test_parser_accepts_the_length_limits() -> None:
    raw = _reply(command="x" * 4000, expected_failure="y" * 2000, notes="z" * 4000)
    spec = parse_repro_reply(raw)
    assert (len(spec.command), len(spec.expected_failure), len(spec.notes)) == (4000, 2000, 4000)


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("not json", "analizer reply is not valid JSON"),
        ("[1, 2]", "analizer reply is not a JSON object"),
        (json.dumps({"command": CMD, "expected_failure": EXPECTED}), "is missing a required key"),
        (_reply(extra="x"), "has a key outside the schema"),
        (_reply(command=""), "has an empty text field"),
        (_reply(expected_failure=""), "has an empty text field"),
        (_reply(command="x" * 4001), "over its length limit"),
        (_reply(expected_failure="y" * 2001), "over its length limit"),
        (_reply(notes="z" * 4001), "over its length limit"),
        (_reply(command=7), "not a string"),
        (_reply(command="   \n"), "`command` is blank"),
        (_reply(expected_failure="\t"), "`expected_failure` is blank"),
        (_reply(command="pytest\u0000x"), "`command` holds a NUL character"),
        (_reply(notes="a\u0000"), "`notes` holds a NUL character"),
        (_reply(expected_failure="\u0000"), "`expected_failure` holds a NUL character"),
        ('{"command": "a\x00", "expected_failure": "b", "notes": ""}', "holds a NUL character"),
    ],
)
def test_parser_rejects(raw: str, message: str) -> None:
    with pytest.raises(ProducerOutputError, match=message):
        parse_repro_reply(raw)


def test_parser_messages_never_echo_the_reply() -> None:
    with pytest.raises(ProducerOutputError) as exc:
        parse_repro_reply(_reply(extra="SECRET-REPLY-TEXT"))
    assert "SECRET-REPLY-TEXT" not in str(exc.value)


# --- repro.md round trip ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "spec",
    [
        ReproSpec(command=CMD, expected_failure=EXPECTED, notes=""),
        ReproSpec(
            command="python -c 'import atlas; assert atlas.total() == 42'\n",
            expected_failure="line one\n\nCommand:\n```\nfake heading\n",
            notes="````` five backticks and ``` three\nNotes:\n```\n",
        ),
        ReproSpec(command="`echo`", expected_failure="``", notes="\n"),
    ],
)
def test_repro_md_round_trips_exactly(spec: ReproSpec) -> None:
    text = render_repro_md(spec)
    assert parse_repro_md(text) == spec
    assert render_repro_md(parse_repro_md(text)) == text


def test_render_repro_md_shape() -> None:
    text = render_repro_md(ReproSpec(command="pytest -x", expected_failure="boom", notes=""))
    assert text == (
        "# Repro\n\nCommand:\n```\npytest -x\n```\n\nExpected failure:\n```\nboom\n```\n\n"
        "Notes:\n```\n\n```\n"
    )


@pytest.mark.parametrize(
    "text",
    [
        "",
        "# Repro\n",
        # A four-backtick fence the renderer would not pick.
        "# Repro\n\nCommand:\n````\npytest\n````\n\nExpected failure:\n```\nboom\n```\n\n"
        "Notes:\n```\n\n```\n",
        # Trailing text after the last fence.
        render_repro_md(ReproSpec(command="pytest", expected_failure="boom", notes="")) + "x",
        # A blank command.
        "# Repro\n\nCommand:\n```\n \n```\n\nExpected failure:\n```\nboom\n```\n\n"
        "Notes:\n```\n\n```\n",
    ],
)
def test_parse_repro_md_refuses_text_it_did_not_render(text: str) -> None:
    with pytest.raises(ProducerOutputError):
        parse_repro_md(text)


# --- prompt and coder context -----------------------------------------------------------------


def test_repro_prompt_carries_title_brief_and_feedback() -> None:
    prompt = build_repro_prompt("Fix report totals", "Totals are off by one.", "REWORK-NOTE")
    assert "Fix report totals" in prompt and "Totals are off by one." in prompt
    assert "REWORK-NOTE" in prompt
    first = build_repro_prompt("Fix report totals", None, "")
    assert "None: this is the first round." in first
    assert "=== brief ===\nFix report totals\n" in first


def test_coder_repro_context_embeds_repro_md() -> None:
    repro_md = render_repro_md(ReproSpec(command=CMD, expected_failure=EXPECTED, notes=""))
    context = coder_repro_context(repro_md)
    assert f"<<<BEGIN repro.md>>>\n{repro_md}\n<<<END repro.md>>>\n" in context
    assert "regression test" in context and "exit 0" in context


# --- the red rule (AC-9) ----------------------------------------------------------------------

ASSERTION_LOG = (
    "F\n=== FAILURES ===\n    assert total == 42\nE   AssertionError: assert 41 == 42\n"
    "1 failed in 0.12s\n"
)


def test_exit_one_with_an_assertion_log_is_red() -> None:
    assert repro_refusal_reason(1, ASSERTION_LOG) is None
    assert is_red(1, ASSERTION_LOG) is True


@pytest.mark.parametrize(
    ("exit_code", "reason"),
    [
        (0, "passed"),
        (124, "timed out"),
        (126, "command could not run"),
        (127, "command could not run"),
        (128, "killed by signal"),
        (137, "killed by signal"),
        (-9, "killed by signal"),
    ],
)
def test_fixed_exit_codes_are_not_red(exit_code: int, reason: str) -> None:
    # The assertion log does not rescue them: the exit-code rules come first.
    assert repro_refusal_reason(exit_code, ASSERTION_LOG) == reason
    assert is_red(exit_code, ASSERTION_LOG) is False


def test_markers_are_the_pinned_pytest_strings() -> None:
    assert NOT_RED_LOG_MARKERS == (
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


MARKER_LINES = (
    "ERROR: file or directory not found: tests/test_missing.py\n",
    "ERROR: module or package not found: atlas.missing (missing __init__.py?)\n",
    "ERROR: not found: /repo/tests/test_atlas.py::test_nope\n",
    "_____ ERROR collecting tests/test_atlas.py _____\n",
    "!!!!! Interrupted: 1 error during collection !!!!!\n",
    "no tests ran in 0.01s\n",
    "INTERNALERROR> Traceback (most recent call last):\n",
    "ERROR: usage: pytest [options] [file_or_dir] [file_or_dir] [...]\n",
    "ImportError while loading conftest '/repo/tests/conftest.py'.\n",
)


@pytest.mark.parametrize("exit_code", [1, 2, 3, 4, 5])
@pytest.mark.parametrize("marker_line", MARKER_LINES)
def test_marker_hits_are_not_red(exit_code: int, marker_line: str) -> None:
    log = f"collected 0 items\n{marker_line}"
    assert repro_refusal_reason(exit_code, log) == "collection, usage or import error"
    assert is_red(exit_code, log) is False


def test_every_marker_has_a_case() -> None:
    for marker in NOT_RED_LOG_MARKERS:
        assert any(marker in line for line in MARKER_LINES), marker


# Real pytest 9.1.1 output (exit 4), captured from this repo's .venv.
PYTEST_USAGE_ERROR_LOG = (
    "ERROR: usage: pytest [options] [file_or_dir] [file_or_dir] [...]\n"
    "pytest: error: unrecognized arguments: --bogus-option\n"
    "  inifile: None\n"
    "  rootdir: /repo"
)
PYTEST_CONFTEST_IMPORT_LOG = (
    "ImportError while loading conftest '/repo/tests/conftest.py'.\n"
    "conftest.py:1: in <module>\n"
    "    import no_such_module_xyz\n"
    "E   ModuleNotFoundError: No module named 'no_such_module_xyz'"
)


@pytest.mark.parametrize("log", [PYTEST_USAGE_ERROR_LOG, PYTEST_CONFTEST_IMPORT_LOG])
def test_pytest_usage_and_conftest_import_errors_are_not_red(log: str) -> None:
    assert repro_refusal_reason(4, log) == "collection, usage or import error"
    assert is_red(4, log) is False


def test_exit_4_without_a_marker_is_red() -> None:
    """Exit 4 is not refused by code alone: a non-pytest command may fail with it."""
    assert is_red(4, "make: *** [check] Error 4\n") is True


def test_markers_are_case_sensitive() -> None:
    assert is_red(1, "error collecting things\nNO TESTS RAN\n") is True


# --- red_green.md (D-7) -----------------------------------------------------------------------


def test_compose_red_green_md_is_byte_exact() -> None:
    red_log = "E   AssertionError: assert 41 == 42\n```py\nprint(1)\n```\n1 failed"
    green_log = "1 passed in 0.10s"
    text = compose_red_green_md(
        command="uv run pytest tests/test_atlas.py -x",
        expected_failure="AssertionError: assert 41 == 42",
        red_sha="a" * 40,
        red_exit=1,
        red_log=red_log,
        green_sha="c" * 40,
        green_exit=0,
        green_log=green_log,
    )
    expected = (
        "# Repro evidence\n"
        "\n"
        "Expected failure: AssertionError: assert 41 == 42\n"
        "\n"
        "Command:\n"
        "```\n"
        "uv run pytest tests/test_atlas.py -x\n"
        "```\n"
        "\n"
        "## Red (before fix)\n"
        "Commit: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n"
        "Exit: 1\n"
        "Log tail:\n"
        "````\n"
        "E   AssertionError: assert 41 == 42\n"
        "```py\n"
        "print(1)\n"
        "```\n"
        "1 failed\n"
        "````\n"
        "\n"
        "## Green (after fix)\n"
        "Commit: cccccccccccccccccccccccccccccccccccccccc\n"
        "Exit: 0\n"
        "Log tail:\n"
        "```\n"
        "1 passed in 0.10s\n"
        "```\n"
    )
    assert text == expected


def test_compose_red_green_md_keeps_only_the_log_tail() -> None:
    assert RED_GREEN_LOG_TAIL == 4000
    red_log = "HEAD-OF-LOG " + "r" * 5000 + " END"
    text = compose_red_green_md(
        command="pytest",
        expected_failure="boom",
        red_sha="a" * 40,
        red_exit=1,
        red_log=red_log,
        green_sha="c" * 40,
        green_exit=0,
        green_log="ok",
    )
    assert "HEAD-OF-LOG" not in text
    assert f"```\n{red_log[-4000:]}\n```\n" in text


def test_fence_is_sized_on_the_tail_not_the_whole_log() -> None:
    # A long backtick run cut off by the tail must not widen the fence.
    red_log = "`" * 10 + "x" * 4000
    text = compose_red_green_md(
        command="pytest",
        expected_failure="boom",
        red_sha="a" * 40,
        red_exit=1,
        red_log=red_log,
        green_sha="c" * 40,
        green_exit=0,
        green_log="ok",
    )
    assert "Log tail:\n```\n" + "x" * 4000 + "\n```\n" in text
