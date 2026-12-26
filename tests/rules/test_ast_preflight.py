"""Pure AST preflight rules: headings, AC coverage, external-action markers, the contract."""

from __future__ import annotations

import pytest

from bureau.rules.ast_preflight import (
    ESCAPED_EXTERNAL_ACTION_MARKER,
    EXTERNAL_ACTION_MARKER,
    EXTERNAL_ACTION_PHRASES,
    EXTERNAL_ACTION_WORDS,
    NEGATIONS,
    REQUIRED_SPEC_HEADINGS,
    PreflightError,
    check_prompts,
    check_spec_plan,
    contract_text,
    format_report,
)

SPEC = """# Spec: Atlas usage export

## Requirements

Atlas writes one usage row per tenant each night.

## Acceptance criteria (run-local)

- **AC-1 (usage row).** One row per tenant; traces to project `AC-12`, see AC-4.
- `AC-2` The export is idempotent.

### AC-3: report shape

The report keeps the CSV columns.

AC-9 is out of scope here: a paragraph label is not a definition.

- Later work, see AC-8.

| Label | Note |
|---|---|
| AC-7 | a table cell is not a definition |

## Architecture

A pure formatter and one repository method.

## Design-model summary

Rows are keyed by tenant and day.
"""

PLAN = """# Plan

Intro text with no unit.

## Phase 1: rows

Build the row writer (AC-1) for project `AC-20`.

### Step 1a

```bash
uv run pytest tests/test_rows.py  # AC-2
```

## Phase 2: report

Shape the report for AC-3.
"""

PROMPTS = """# Prompts

## 01 rows

Covers AC-1 and AC-2.

## 02 report

Covers AC-3.
"""


def _codes(report: tuple[PreflightError, ...]) -> list[tuple[str, str, str, str]]:
    return [(e.code, e.artifact, e.unit, e.detail) for e in report]


def _unit_plan(body: str) -> str:
    return f"# Plan\n\n## Phase 1\n\nCovers AC-1, AC-2 and AC-3.\n\n## Phase 2\n\n{body}\n"


def _unit_prompts(body: str) -> str:
    return f"# Prompts\n\n## 01 all\n\nCovers AC-1, AC-2 and AC-3.\n\n## 02 step\n\n{body}\n"


# --- conforming fixture and determinism ---------------------------------------------------


def test_conforming_fixture_has_zero_errors() -> None:
    assert check_spec_plan(SPEC, PLAN) == ()
    assert check_prompts(SPEC, PLAN, PROMPTS) == ()
    assert format_report(()) == "AST preflight passed: no problems found."


def test_same_input_gives_equal_ordered_reports() -> None:
    plan = "## Only\n\nCites AC-9 and AC-8, then we push and deploy.\n"
    first = check_spec_plan(SPEC, plan)
    second = check_spec_plan(SPEC, plan)
    assert first == second
    assert list(first) == sorted(first)
    assert len(first) > 3


# --- one failing fixture per error code ---------------------------------------------------


def test_missing_heading_in_spec() -> None:
    spec = SPEC.replace("## Architecture", "## Design notes")
    assert _codes(check_spec_plan(spec, PLAN)) == [
        ("missing_heading", "spec.md", "", "Architecture")
    ]


def test_missing_heading_in_plan_and_prompts() -> None:
    plan_no_h2 = "# Plan\n\n### Step\n\nCovers AC-1, AC-2 and AC-3.\n"
    assert _codes(check_spec_plan(SPEC, plan_no_h2)) == [
        ("missing_heading", "plan.md", "", "at least one H2")
    ]
    prompts_no_h2 = "# Prompts\n\nCovers AC-1, AC-2 and AC-3.\n"
    codes = _codes(check_prompts(SPEC, PLAN, prompts_no_h2))
    assert ("missing_heading", "prompts.md", "", "at least one H2") in codes


def test_ac_none_defined() -> None:
    spec = SPEC.replace(
        "- **AC-1 (usage row).** One row per tenant; traces to project `AC-12`, see AC-4.\n"
        "- `AC-2` The export is idempotent.\n\n### AC-3: report shape\n",
        "- Rows exist.\n",
    )
    codes = _codes(check_spec_plan(spec, "## Phase\n\nBuild rows.\n"))
    assert codes == [("ac_none_defined", "spec.md", "Acceptance criteria", "")]


def test_ac_unplanned() -> None:
    plan = PLAN.replace("Shape the report for AC-3.", "Shape the report.")
    assert _codes(check_spec_plan(SPEC, plan)) == [("ac_unplanned", "plan.md", "", "AC-3")]


def test_ac_unprompted() -> None:
    prompts = PROMPTS.replace("Covers AC-3.", "Covers the report.")
    assert _codes(check_prompts(SPEC, PLAN, prompts)) == [
        ("ac_unprompted", "prompts.md", "", "AC-3")
    ]


def test_ac_undefined_in_plan_and_prompts() -> None:
    plan = PLAN.replace("Shape the report for AC-3.", "Shape the report for AC-3 and AC-7.")
    assert _codes(check_spec_plan(SPEC, plan)) == [
        ("ac_undefined", "plan.md", "Phase 2: report", "AC-7")
    ]
    prompts = PROMPTS.replace("Covers AC-3.", "Covers AC-3 and AC-7.")
    assert _codes(check_prompts(SPEC, PLAN, prompts)) == [
        ("ac_undefined", "prompts.md", "02 report", "AC-7")
    ]


def test_external_action_ungated() -> None:
    plan = PLAN.replace("Shape the report for AC-3.", "Shape the report for AC-3, then deploy.")
    assert _codes(check_spec_plan(SPEC, plan)) == [
        ("external_action_ungated", "plan.md", "Phase 2: report", "deploy")
    ]


def test_format_report_names_artifact_unit_and_term() -> None:
    plan = PLAN.replace("Shape the report for AC-3.", "Cites AC-7, then deploy.")
    notes = format_report(check_spec_plan(SPEC, plan))
    assert 'plan.md, unit "Phase 2: report"' in notes
    assert "AC-7" in notes
    assert "AC-3" in notes
    assert '"deploy"' in notes
    assert EXTERNAL_ACTION_MARKER in notes


# --- definitions, references, fences ------------------------------------------------------


def test_body_cross_references_add_no_definition() -> None:
    # The SPEC body cites "project `AC-12`" and "see AC-4": neither may become a definition,
    # so a plan citing AC-4 is undefined and nothing asks a plan to cover AC-12 or AC-4.
    report = check_spec_plan(SPEC, PLAN.replace("for AC-3.", "for AC-3 and AC-4."))
    assert _codes(report) == [("ac_undefined", "plan.md", "Phase 2: report", "AC-4")]


def test_project_label_in_plan_raises_no_undefined() -> None:
    plan = PLAN.replace("for AC-3.", "for AC-3, per project AC-20 and Project `AC-21`.")
    assert check_spec_plan(SPEC, plan) == ()


def test_reference_inside_a_fence_counts() -> None:
    # AC-2 is cited only inside the fenced block of "Step 1a".
    assert check_spec_plan(SPEC, PLAN) == ()
    plan = PLAN.replace("  # AC-2", "")
    assert _codes(check_spec_plan(SPEC, plan)) == [("ac_unplanned", "plan.md", "", "AC-2")]


def test_underscore_strong_and_ordered_list_definition() -> None:
    spec = SPEC.replace("### AC-3: report shape", "1. __AC-3__ report shape")
    assert check_spec_plan(spec, PLAN) == ()
    unplanned = PLAN.replace("Shape the report for AC-3.", "Shape the report.")
    assert _codes(check_spec_plan(spec, unplanned)) == [("ac_unplanned", "plan.md", "", "AC-3")]
    underscored_ref = PLAN.replace("for AC-3.", "for __AC-3__.")
    assert check_spec_plan(spec, underscored_ref) == ()


def test_repeated_definition_counts_once() -> None:
    spec = SPEC.replace("- `AC-2` The export", "- AC-1 again.\n- `AC-2` The export")
    assert check_spec_plan(spec, PLAN) == ()


def test_text_before_the_first_unit_belongs_to_no_unit() -> None:
    plan = PLAN.replace("Intro text with no unit.", "Intro cites AC-9.")
    assert check_spec_plan(SPEC, plan) == ()


@pytest.mark.parametrize(
    "heading",
    [
        "Acceptance criteria",
        "acceptance criteria (run-local)",
        "Acceptance criteria: v2",
        "Acceptance criteria(v2)",
    ],
)
def test_heading_match_accepts(heading: str) -> None:
    spec = SPEC.replace("## Acceptance criteria (run-local)", f"## {heading}")
    assert check_spec_plan(spec, PLAN) == ()


@pytest.mark.parametrize("heading", ["Acceptance", "Acceptance criteriaX", "Criteria"])
def test_heading_match_rejects(heading: str) -> None:
    spec = SPEC.replace("## Acceptance criteria (run-local)", f"## {heading}")
    codes = _codes(check_spec_plan(spec, PLAN))
    assert ("missing_heading", "spec.md", "", "Acceptance criteria") in codes


# --- external actions ---------------------------------------------------------------------

LEXICON = (*EXTERNAL_ACTION_WORDS, *EXTERNAL_ACTION_PHRASES)


@pytest.mark.parametrize("term", LEXICON)
def test_every_lexicon_entry_needs_the_marker_in_plan(term: str) -> None:
    unmarked = _unit_plan(f"Then we {term} it.")
    assert _codes(check_spec_plan(SPEC, unmarked)) == [
        ("external_action_ungated", "plan.md", "Phase 2", term)
    ]
    marked = _unit_plan(f"{EXTERNAL_ACTION_MARKER} Then we {term} it.")
    assert check_spec_plan(SPEC, marked) == ()


@pytest.mark.parametrize("term", LEXICON)
def test_every_lexicon_entry_needs_the_marker_in_prompts(term: str) -> None:
    unmarked = _unit_prompts(f"Then we {term.upper()} it.")
    assert _codes(check_prompts(SPEC, PLAN, unmarked)) == [
        ("external_action_ungated", "prompts.md", "02 step", term)
    ]
    marked = _unit_prompts(f"Then we {term} it.\n\n```text\n{EXTERNAL_ACTION_MARKER}\n```")
    assert check_prompts(SPEC, PLAN, marked) == ()


def test_no_term_and_no_marker_is_clean() -> None:
    assert check_spec_plan(SPEC, _unit_plan("Release the lease and send the row.")) == ()


@pytest.mark.parametrize("text", ["Never push the tag.", "Do not open a PR here."])
def test_negated_match_is_clean(text: str) -> None:
    assert check_spec_plan(SPEC, _unit_plan(text)) == ()
    assert check_prompts(SPEC, PLAN, _unit_prompts(text)) == ()


def test_push_the_tag_is_an_error() -> None:
    assert _codes(check_spec_plan(SPEC, _unit_plan("Push the tag."))) == [
        ("external_action_ungated", "plan.md", "Phase 2", "push")
    ]


PUSH_ERROR = [("external_action_ungated", "plan.md", "Phase 2", "push")]


def test_negation_is_limited_to_three_words_and_one_sentence() -> None:
    far = _unit_plan("Do not stop here, then later push the tag.")
    assert _codes(check_spec_plan(SPEC, far)) == PUSH_ERROR
    other_sentence = _unit_plan("Never stop. Push the tag.")
    assert _codes(check_spec_plan(SPEC, other_sentence)) == PUSH_ERROR
    other_block = _unit_plan("- never\n- push the tag")
    assert _codes(check_spec_plan(SPEC, other_block)) == PUSH_ERROR
    second_match = _unit_plan("Never push the branch, then push the tag.")
    assert _codes(check_spec_plan(SPEC, second_match)) == PUSH_ERROR


def test_negation_window_is_exactly_three_words() -> None:
    # A window of 1 fails the first assertion, a window of 4 fails the second.
    assert check_spec_plan(SPEC, _unit_plan("Never a b push the tag.")) == ()
    assert _codes(check_spec_plan(SPEC, _unit_plan("Never a b c push the tag."))) == PUSH_ERROR


def test_semicolon_ends_the_negation_sentence() -> None:
    assert _codes(check_spec_plan(SPEC, _unit_plan("No tests needed; push the tag."))) == PUSH_ERROR


@pytest.mark.parametrize(
    "text",
    ["Don't push the tag.", "Don\u2019t push the tag.", "Ship the row without a push."],
)
def test_apostrophe_forms_and_without_negate(text: str) -> None:
    assert check_spec_plan(SPEC, _unit_plan(text)) == ()


# --- external actions on rendered inline text ---------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Then open a `PR` for it.",
        "Then open a **PR** for it.",
        "Then open a _PR_ for it.",
        "Then [open a PR](https://example.com/x) for it.",
        "Then open a\nPR for it.",
    ],
)
def test_formatting_does_not_hide_a_phrase(text: str) -> None:
    assert _codes(check_spec_plan(SPEC, _unit_plan(text))) == [
        ("external_action_ungated", "plan.md", "Phase 2", "open a pr")
    ]


@pytest.mark.parametrize(
    "text",
    [
        "Read [the notes](https://example.com/deploy/notes) first.",
        "Read <https://deploy.example.com> first.",
        "See ![a diagram](https://example.com/push.png) first.",
    ],
)
def test_link_targets_do_not_trip_the_check(text: str) -> None:
    assert check_spec_plan(SPEC, _unit_plan(text)) == ()


@pytest.mark.parametrize("text", ["Run the pre-deploy check.", "Edit deploy.sh first."])
def test_hyphens_and_dots_are_word_breaks(text: str) -> None:
    assert _codes(check_spec_plan(SPEC, _unit_plan(text))) == [
        ("external_action_ungated", "plan.md", "Phase 2", "deploy")
    ]


@pytest.mark.parametrize("text", ["Plan a redeploy later.", "Rotate the deploy_key file."])
def test_letters_digits_and_underscores_join_words(text: str) -> None:
    assert check_spec_plan(SPEC, _unit_plan(text)) == ()


@pytest.mark.parametrize(
    "marker",
    [
        "[EXTERNAL-ACTION]",
        r"\[EXTERNAL-ACTION\]",
        "**[EXTERNAL-ACTION]**",
        "`[EXTERNAL-ACTION]`",
        "```text\n\\[EXTERNAL-ACTION\\]\n```\n\n",
    ],
)
def test_marker_forms_are_accepted(marker: str) -> None:
    assert check_spec_plan(SPEC, _unit_plan(f"{marker} Then push the tag.")) == ()


def test_term_inside_a_fence_counts() -> None:
    plan = _unit_plan("```bash\ngit push origin main\n```")
    assert _codes(check_spec_plan(SPEC, plan)) == [
        ("external_action_ungated", "plan.md", "Phase 2", "push")
    ]


# --- the producer contract ----------------------------------------------------------------

PROBES = (
    "Acceptance criteria (run-local)",
    "first content of a list item",
    "preceded by the word project",
    "each H2 or H3 section of plan.md is one unit",
)


# The closed D-6 lists from the run spec, typed out so a dropped or added entry turns red.
D6_WORDS = (
    "deploy",
    "deploys",
    "deployed",
    "deployment",
    "publish",
    "publishes",
    "published",
    "merge",
    "merges",
    "merged",
    "push",
    "pushes",
    "pushed",
    "production",
)
D6_PHRASES = (
    "send an email",
    "send the email",
    "send email",
    "email the",
    "post to slack",
    "send a slack message",
    "post to the channel",
    "send a message to",
    "fire the webhook",
    "call the webhook",
    "post to the webhook",
    "dns record",
    "update dns",
    "change dns",
    "charge the card",
    "issue a refund",
    "make a payment",
    "send payment",
    "open a pr",
    "open the pr",
    "open a pull request",
    "create a pull request",
    "create a pr",
    "open an issue",
    "create an issue",
    "file an issue",
    "comment on the pr",
    "comment on the issue",
)
D6_NEGATIONS = ("not", "never", "no", "without", "don't", "do not", "must not")


def test_external_action_words_match_d6() -> None:
    assert EXTERNAL_ACTION_WORDS == D6_WORDS


def test_external_action_phrases_match_d6() -> None:
    assert EXTERNAL_ACTION_PHRASES == D6_PHRASES


def test_negations_match_d6() -> None:
    assert NEGATIONS == D6_NEGATIONS


def test_contract_names_every_constant_entry() -> None:
    text = contract_text()
    entries = (
        *REQUIRED_SPEC_HEADINGS,
        *LEXICON,
        *NEGATIONS,
        EXTERNAL_ACTION_MARKER,
        ESCAPED_EXTERNAL_ACTION_MARKER,
    )
    for entry in entries:
        assert f"`{entry}`" in text, entry


@pytest.mark.parametrize("probe", PROBES)
def test_contract_states_each_unlisted_rule_once(probe: str) -> None:
    # Prompt 05 asserts the same probes on every producer prompt: deleting a rule's sentence
    # must turn this red.
    assert contract_text().count(probe) == 1


def test_contract_is_deterministic() -> None:
    assert contract_text() == contract_text()
