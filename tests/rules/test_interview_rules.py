"""Pure interview rules: slot bounds, heading rules, deterministic spec, grill, briefs."""

from __future__ import annotations

import hashlib

import pytest

from bureau.exceptions import InvalidRequestError, SpecIncompleteError
from bureau.rules.interview import (
    GRILL_OPTIONS,
    HEADING_LINE,
    INTAKE_PHASES,
    MAX_QUESTION_JSON_BYTES,
    SPEC_SLOTS,
    compose_cold_task_md,
    compose_task_brief,
    format_turn_provenance,
    grill_question,
    grill_transition,
    missing_slots,
    normalize_slot_value,
    normalize_turn_question,
    render_spec_markdown,
    validate_spec_markdown,
)

SLOTS = {
    "outcome": "Atlas exports nightly usage reports.",
    "scope": "- export job\n- report table\n\n### Notes\nKeep the CSV shape.",
    "non_goals": "No dashboard work.",
    "risk_surfaces": "S2: writes report rows.",
    "acceptance_criteria": "1. Report row per tenant.\n2. #hashtag stays literal.",
}


def _spec() -> str:
    return render_spec_markdown("Usage export", "20261207-usage-export", "atlas-service", SLOTS)


# --- normalisation ---------------------------------------------------------------------------


@pytest.mark.parametrize("blank", ["", "   ", "\r\n\r\n", "\t"])
def test_blank_slot_value_rejected(blank: str) -> None:
    with pytest.raises(InvalidRequestError):
        normalize_slot_value(blank)


def test_crlf_and_lone_cr_normalised_to_lf_and_stripped() -> None:
    assert normalize_slot_value("  one\r\ntwo\rthree \n") == "one\ntwo\nthree"


@pytest.mark.parametrize("value", ["x" * 8000, "é" * 1333])
def test_slot_size_at_cap_accepted(value: str) -> None:
    assert normalize_slot_value(value) == value


@pytest.mark.parametrize("value", ["x" * 8001, "é" * 1334])
def test_slot_size_over_cap_rejected(value: str) -> None:
    # "é" escapes to six bytes: 1334 characters are 8,004 escaped bytes (AC-15 boundary).
    with pytest.raises(InvalidRequestError):
        normalize_slot_value(value)


@pytest.mark.parametrize(
    "value",
    [
        "# X",
        "## X",
        "#\tX",
        "##",
        "#",
        "   ## X",
        "intro\n## X\nmore",
        "Acceptance criteria\n---",
        "Title\n===",
        "before\n---\nafter",
        "---",
    ],
)
def test_heading_shapes_rejected(value: str) -> None:
    with pytest.raises(InvalidRequestError):
        normalize_slot_value(value)


@pytest.mark.parametrize(
    "value",
    # The indented line follows text: strip() would dedent a leading one into a real heading.
    ["### X", "#hashtag", "code:\n    ## X", "***", "- item", "text\n___\nmore"],
)
def test_allowed_shapes_kept(value: str) -> None:
    assert normalize_slot_value(value) == value.strip()


def test_question_cap_and_empty_allowed() -> None:
    assert normalize_turn_question("") == ""
    assert normalize_turn_question(" Which tenant?\r\n ") == "Which tenant?"
    assert normalize_turn_question("q" * MAX_QUESTION_JSON_BYTES) == "q" * 2000
    with pytest.raises(InvalidRequestError):
        normalize_turn_question("q" * 2001)
    with pytest.raises(InvalidRequestError):
        normalize_turn_question("é" * 334)


# --- slots and spec rendering -----------------------------------------------------------------


def test_missing_slots_in_canonical_order() -> None:
    assert missing_slots([]) == SPEC_SLOTS
    assert missing_slots(["acceptance_criteria", "outcome"]) == (
        "scope",
        "non_goals",
        "risk_surfaces",
    )
    assert missing_slots(SPEC_SLOTS) == ()


def test_render_is_deterministic_and_canonical() -> None:
    first = _spec()
    reordered = dict(reversed(list(SLOTS.items())))
    second = render_spec_markdown(
        "Usage export", "20261207-usage-export", "atlas-service", reordered
    )
    assert first == second
    assert (
        hashlib.sha256(first.encode("utf-8")).hexdigest()
        == hashlib.sha256(second.encode("utf-8")).hexdigest()
    )
    assert first.startswith("# Spec: Usage export\n\n")
    assert "20261207-usage-export" in first and "atlas-service" in first
    headings = [line for line in first.split("\n") if line.startswith("## ")]
    assert headings == [
        "## Outcome",
        "## Scope",
        "## Non-goals",
        "## Risk surfaces",
        "## Acceptance criteria",
    ]
    assert SLOTS["scope"] in first
    assert first.endswith("\n") and not first.endswith("\n\n")


@pytest.mark.parametrize("title", ["Line one\nLine two", "Carriage\rreturn"])
def test_render_rejects_multiline_title(title: str) -> None:
    with pytest.raises(InvalidRequestError):
        render_spec_markdown(title, "20261207-x", "atlas-service", SLOTS)


def test_render_refuses_incomplete_slots() -> None:
    partial = {k: v for k, v in SLOTS.items() if k != "scope"}
    with pytest.raises(SpecIncompleteError):
        render_spec_markdown("Usage export", "20261207-x", "atlas-service", partial)


def test_validate_accepts_own_output() -> None:
    validate_spec_markdown(_spec())


def test_validate_rejects_missing_heading() -> None:
    with pytest.raises(InvalidRequestError):
        validate_spec_markdown(_spec().replace("## Non-goals\n", "Non-goals\n"))


def test_validate_rejects_reordered_headings() -> None:
    text = _spec().replace("## Outcome", "## TMP").replace("## Scope", "## Outcome")
    text = text.replace("## TMP", "## Scope")
    with pytest.raises(InvalidRequestError):
        validate_spec_markdown(text)


def test_validate_rejects_setext_underline() -> None:
    with pytest.raises(InvalidRequestError):
        validate_spec_markdown(_spec().replace("No dashboard work.", "Forged\n---"))


def test_validate_rejects_second_h1() -> None:
    with pytest.raises(InvalidRequestError):
        validate_spec_markdown(_spec() + "\n# Another title\n")


def test_validate_rejects_h1_not_first_line() -> None:
    with pytest.raises(InvalidRequestError):
        validate_spec_markdown("intro\n" + _spec())


# --- grill ------------------------------------------------------------------------------------


def test_grill_question_and_options() -> None:
    assert grill_question(2) == (
        "Ratify spec.md v2 before any build worker starts?"
        " approve starts the build; revise reopens the interview."
    )
    assert [key for _, key, _ in GRILL_OPTIONS] == ["approve", "revise"]
    assert frozenset({"interview", "spec_ratification"}) == INTAKE_PHASES


@pytest.mark.parametrize("raw", ["approve", "APPROVE", "  Approve "])
def test_grill_approve_normalised(raw: str) -> None:
    t = grill_transition(raw)
    assert (t.decision, t.enqueue, t.run_status, t.run_phase) == (
        "approve",
        True,
        "queued",
        "queued",
    )


def test_grill_revise_normalised() -> None:
    t = grill_transition(" Revise ")
    assert (t.decision, t.enqueue, t.run_status, t.run_phase) == (
        "revise",
        False,
        "awaiting_human",
        "interview",
    )


@pytest.mark.parametrize("raw", ["hold", "", "approved"])
def test_grill_other_decisions_invalid(raw: str) -> None:
    with pytest.raises(InvalidRequestError):
        grill_transition(raw)


def test_turn_provenance_carries_question_and_answers() -> None:
    body = format_turn_provenance("What ships?", {"outcome": "Reports.", "scope": "Export."})
    assert "What ships?" in body
    assert body.index("outcome") < body.index("Reports.") < body.index("scope")
    assert "Export." in body


# --- brief and cold task.md -------------------------------------------------------------------


NOTES = ["Build the export job.", "Steering: keep CSV."]


def test_brief_without_spec_is_todays_text() -> None:
    assert compose_task_brief(None, NOTES) == "\n\n".join(NOTES)
    assert compose_task_brief(None, []) == ""


def test_brief_with_spec_puts_spec_first() -> None:
    spec = _spec()
    assert compose_task_brief(spec, NOTES) == "\n\n".join([spec.strip(), *NOTES])


def test_cold_task_md_without_spec_is_todays_text() -> None:
    brief = compose_task_brief(None, NOTES)
    assert compose_cold_task_md("Usage export", None, NOTES) == f"# Usage export\n\n{brief}\n"


def test_cold_task_md_with_spec_has_one_h1() -> None:
    text = compose_cold_task_md("Usage export", _spec(), NOTES)
    assert text.startswith("# Spec: Usage export\n")
    h1_lines = [
        m.group(0)
        for m in HEADING_LINE.finditer(text)
        if not m.group(0).lstrip(" ").startswith("##")
    ]
    assert len(h1_lines) == 1
    assert text.endswith(NOTES[-1] + "\n")
