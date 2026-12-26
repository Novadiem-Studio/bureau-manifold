"""Planning rules: producer schemas and parsers, prompt builders, bounce window, fork options.

Run-local AC-19 (producers are told the preflight contract), the `fork_options` part of AC-17,
and the producer parser part of AC-18.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import BaseModel

from bureau.exceptions import ProducerOutputError
from bureau.rules import ast_preflight
from bureau.rules.planning import (
    ANALIZER_JSON_SCHEMA,
    ARCHITECT_JSON_SCHEMA,
    CONDUCTOR_ATTEMPTS,
    MAX_ARTIFACT_CHARS,
    MAX_PLANNING_BOUNCES,
    PLANNING_PHASES,
    SPELLWRIGHT_JSON_SCHEMA,
    AnalizerReply,
    ArchitectReply,
    ForkCause,
    SpellwrightReply,
    bounce_window_exhausted,
    build_analizer_prompt,
    build_architect_prompt,
    build_spellwright_prompt,
    fork_options,
    parse_analizer_reply,
    parse_architect_reply,
    parse_spellwright_reply,
)

PHASE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,47}$")

# Neutral inputs: nothing here mentions a lexicon entry or a heading name, so a term found in a
# builder's output came from the contract text.
TITLE = "Atlas tenant report"
BRIEF = "Atlas writes one row per tenant each night."
SCOPE = ("src/atlas/**", "tests/atlas/*.py")
NOTES = ("tighten criterion two", "rename the formatter")


def _analizer(**overrides: Any) -> str:
    args: dict[str, Any] = {
        "title": TITLE,
        "brief": BRIEF,
        "scope_globs": SCOPE,
        "rework_notes": NOTES,
        "spec_md": None,
    }
    args.update(overrides)
    return build_analizer_prompt(**args)


def _architect(**overrides: Any) -> str:
    args: dict[str, Any] = {
        "workflow": "feature",
        "title": TITLE,
        "brief": BRIEF,
        "scope_globs": SCOPE,
        "rework_notes": NOTES,
        "spec_md": None,
        "plan_md": None,
    }
    args.update(overrides)
    return build_architect_prompt(**args)


def _spellwright(**overrides: Any) -> str:
    args: dict[str, Any] = {
        "title": TITLE,
        "brief": BRIEF,
        "scope_globs": SCOPE,
        "rework_notes": NOTES,
        "spec_md": None,
        "plan_md": None,
        "prompts_md": None,
    }
    args.update(overrides)
    return build_spellwright_prompt(**args)


BUILDERS: list[Callable[..., str]] = [_analizer, _architect, _spellwright]
BUILDER_IDS = ["analizer", "architect", "spellwright"]


# --- phases and limits ---------------------------------------------------------------------------


def test_planning_phases_are_the_named_block_and_match_the_phase_pattern() -> None:
    assert PLANNING_PHASES == (
        "queued",
        "triage",
        "awaiting_triage_decision",
        "awaiting_triage_fork",
        "analysis",
        "awaiting_analysis_fork",
        "architecture",
        "awaiting_design_model",
        "spec_plan_review",
        "awaiting_spec_plan_fork",
        "prompts",
        "prompts_review",
        "awaiting_prompts_fork",
        "planning_complete",
    )
    assert all(PHASE_PATTERN.fullmatch(phase) for phase in PLANNING_PHASES)
    assert MAX_PLANNING_BOUNCES == 2
    assert CONDUCTOR_ATTEMPTS == 3


# --- schemas and parsers -------------------------------------------------------------------------

REPLY_CASES: list[tuple[str, type[BaseModel], Callable[[str], BaseModel], tuple[str, ...]]] = [
    (ANALIZER_JSON_SCHEMA, AnalizerReply, parse_analizer_reply, ("spec_md",)),
    (ARCHITECT_JSON_SCHEMA, ArchitectReply, parse_architect_reply, ("spec_md", "plan_md")),
    (SPELLWRIGHT_JSON_SCHEMA, SpellwrightReply, parse_spellwright_reply, ("prompts_md",)),
]
REPLY_IDS = ["analizer", "architect", "spellwright"]


@pytest.mark.parametrize(("schema_text", "model", "parser", "keys"), REPLY_CASES, ids=REPLY_IDS)
def test_schema_string_agrees_with_model(
    schema_text: str,
    model: type[BaseModel],
    parser: Callable[[str], BaseModel],
    keys: tuple[str, ...],
) -> None:
    schema = json.loads(schema_text)
    generated = model.model_json_schema()
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert model.model_config.get("extra") == "forbid"
    assert model.model_config.get("strict") is True
    assert set(schema["required"]) == set(generated["required"]) == set(keys)
    assert set(schema["properties"]) == set(generated["properties"]) == set(keys)
    for key in keys:
        ours = schema["properties"][key]
        theirs = generated["properties"][key]
        assert ours["type"] == theirs["type"] == "string"
        assert ours["minLength"] == theirs["minLength"] == 1
        assert ours["maxLength"] == theirs["maxLength"] == MAX_ARTIFACT_CHARS


@pytest.mark.parametrize(("schema_text", "model", "parser", "keys"), REPLY_CASES, ids=REPLY_IDS)
def test_parser_accepts_plain_and_fenced_replies_at_the_size_limits(
    schema_text: str,
    model: type[BaseModel],
    parser: Callable[[str], BaseModel],
    keys: tuple[str, ...],
) -> None:
    for text in ("x", "y" * MAX_ARTIFACT_CHARS):
        payload = json.dumps({key: text for key in keys})
        for raw in (payload, f"```json\n{payload}\n```"):
            reply = parser(raw)
            assert isinstance(reply, model)
            assert all(getattr(reply, key) == text for key in keys)


@pytest.mark.parametrize(("schema_text", "model", "parser", "keys"), REPLY_CASES, ids=REPLY_IDS)
@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("", "empty text field"),
        ("z" * (MAX_ARTIFACT_CHARS + 1), f"over {MAX_ARTIFACT_CHARS} characters"),
        ("   \n\t ", "is blank"),
        (7, "not a string"),
    ],
    ids=["empty", "oversize", "blank", "not-a-string"],
)
def test_parser_refuses_each_bad_field(
    schema_text: str,
    model: type[BaseModel],
    parser: Callable[[str], BaseModel],
    keys: tuple[str, ...],
    value: object,
    message: str,
) -> None:
    good = "fine"
    for bad_key in keys:
        payload = {key: (value if key == bad_key else good) for key in keys}
        with pytest.raises(ProducerOutputError, match=message):
            parser(json.dumps(payload))


@pytest.mark.parametrize(("schema_text", "model", "parser", "keys"), REPLY_CASES, ids=REPLY_IDS)
def test_parser_refuses_bad_shapes_without_echoing_the_reply(
    schema_text: str,
    model: type[BaseModel],
    parser: Callable[[str], BaseModel],
    keys: tuple[str, ...],
) -> None:
    secret = "SECRET-REPLY-TEXT"
    full = {key: "fine" for key in keys}
    cases = [
        secret,
        json.dumps([secret]),
        json.dumps({**full, secret: "x"}),
        json.dumps({key: "fine" for key in keys[1:]}),
    ]
    for raw in cases:
        with pytest.raises(ProducerOutputError) as caught:
            parser(raw)
        assert secret not in str(caught.value)


@pytest.mark.parametrize(("schema_text", "model", "parser", "keys"), REPLY_CASES, ids=REPLY_IDS)
def test_parser_refuses_deep_nesting_with_the_fixed_message(
    schema_text: str,
    model: type[BaseModel],
    parser: Callable[[str], BaseModel],
    keys: tuple[str, ...],
) -> None:
    # Deep enough that the decoder raises RecursionError instead of a ValueError.
    depth = 200_000
    secret = "SECRET-REPLY-TEXT"
    nested = "[" * depth + json.dumps(secret) + "]" * depth
    inside_field = "{" + ", ".join(f"{json.dumps(key)}: {nested}" for key in keys) + "}"
    for raw in (nested, inside_field, f"```json\n{inside_field}\n```"):
        with pytest.raises(ProducerOutputError, match="reply is not valid JSON") as caught:
            parser(raw)
        assert secret not in str(caught.value)


# --- builders ------------------------------------------------------------------------------------


@pytest.mark.parametrize("build", BUILDERS, ids=BUILDER_IDS)
def test_builder_embeds_the_contract_and_every_lexicon_constant(build: Callable[..., str]) -> None:
    prompt = build()
    contract = ast_preflight.contract_text()
    assert contract in prompt
    # Backticked, as the contract renders them, so a bare "no" in prose cannot satisfy it.
    for heading in ast_preflight.REQUIRED_SPEC_HEADINGS:
        assert f"`{heading}`" in prompt
    assert f"`{ast_preflight.EXTERNAL_ACTION_MARKER}`" in prompt
    assert f"`{ast_preflight.ESCAPED_EXTERNAL_ACTION_MARKER}`" in prompt
    for entry in (
        *ast_preflight.EXTERNAL_ACTION_WORDS,
        *ast_preflight.EXTERNAL_ACTION_PHRASES,
        *ast_preflight.NEGATIONS,
    ):
        assert f"`{entry}`" in prompt


@pytest.mark.parametrize("build", BUILDERS, ids=BUILDER_IDS)
@pytest.mark.parametrize(
    "probe",
    [
        "Acceptance criteria (run-local)",
        "first content of a list item",
        "preceded by the word project",
        "each H2 or H3 section of plan.md is one unit",
    ],
)
def test_builder_carries_each_rule_probe_exactly_once(
    build: Callable[..., str], probe: str
) -> None:
    assert ast_preflight.contract_text().count(probe) == 1
    assert build().count(probe) == 1


@pytest.mark.parametrize("build", BUILDERS, ids=BUILDER_IDS)
def test_builder_includes_brief_scope_notes_and_reply_keys(build: Callable[..., str]) -> None:
    prompt = build()
    assert BRIEF in prompt
    assert TITLE in prompt
    for glob in SCOPE:
        assert f"`{glob}`" in prompt
    for note in NOTES:
        assert note in prompt
    assert "whole repository" not in prompt


@pytest.mark.parametrize("build", BUILDERS, ids=BUILDER_IDS)
def test_builder_falls_back_to_title_and_whole_repository(build: Callable[..., str]) -> None:
    for brief in (None, "   "):
        prompt = build(brief=brief, scope_globs=(), rework_notes=())
        assert prompt.count(TITLE) >= 2
        assert BRIEF not in prompt
        assert "whole repository" in prompt


def test_builders_name_their_reply_keys() -> None:
    assert "`spec_md`" in _analizer()
    assert "`plan_md`" not in _analizer()
    assert "`spec_md`" in _architect() and "`plan_md`" in _architect()
    assert "`prompts_md`" in _spellwright()


def test_builders_carry_the_latest_artifacts() -> None:
    spec, plan, prompts = "SPEC-V2-BODY", "PLAN-V2-BODY", "PROMPTS-V1-BODY"
    assert spec in _analizer(spec_md=spec)
    architect = _architect(spec_md=spec, plan_md=plan)
    assert spec in architect and plan in architect
    spellwright = _spellwright(spec_md=spec, plan_md=plan, prompts_md=prompts)
    assert spec in spellwright and plan in spellwright and prompts in spellwright


def test_analizer_asks_no_questions_and_states_assumptions() -> None:
    prompt = _analizer()
    assert "Ask no questions" in prompt
    assert "assumptions" in prompt


def test_architect_reads_the_plan_document_only_for_execute_plan() -> None:
    execute = _architect(workflow="execute-plan")
    feature = _architect(workflow="feature")
    assert "The brief is the plan document" in execute
    assert "repo-relative path" in execute
    assert "The brief is the plan document" not in feature


# Written only from contract_text(): the four required H2s, criteria as list items under the
# acceptance H2, every criterion cited by a plan unit and a prompts unit, and the one unit that
# names an external step carries the marker.
CONTRACT_SPEC = """# Spec

## Requirements

Atlas writes one row per tenant each night.

## Acceptance criteria (run-local)

- AC-1 One row per tenant per night.
- **AC-2** The report keeps its columns.

## Architecture

A pure formatter and one repository method.

## Design-model summary

Rows are keyed by tenant and night.
"""

CONTRACT_PLAN = """# Plan

## Phase 1: rows

Write the row builder for AC-1.

### Step 1b: report

Shape the report for AC-2.

## Phase 2: release

[EXTERNAL-ACTION] Deploy the formatter once AC-1 and AC-2 pass.
"""

CONTRACT_PROMPTS = """# Prompts

## 01 rows

Build the row builder (AC-1).

## 02 report

Build the report (AC-2). Do not deploy anything here.
"""


def test_fixture_written_from_the_contract_passes_preflight() -> None:
    assert ast_preflight.check_spec_plan(CONTRACT_SPEC, CONTRACT_PLAN) == ()
    assert ast_preflight.check_prompts(CONTRACT_SPEC, CONTRACT_PLAN, CONTRACT_PROMPTS) == ()


def test_fixture_without_its_marker_fails_preflight() -> None:
    unmarked = CONTRACT_PLAN.replace("[EXTERNAL-ACTION] ", "")
    assert ast_preflight.check_spec_plan(CONTRACT_SPEC, unmarked) != ()


# --- bounce window -------------------------------------------------------------------------------

WINDOW = datetime(2026, 1, 5, 12, 0, tzinfo=UTC)


def _after(*seconds: int) -> list[datetime]:
    return [WINDOW + timedelta(seconds=s) for s in seconds]


def test_bounce_window_counts_only_starts_after_the_window() -> None:
    assert not bounce_window_exhausted([], WINDOW)
    assert not bounce_window_exhausted(_after(1, 2), WINDOW)
    assert bounce_window_exhausted(_after(1, 2, 3), WINDOW)
    assert bounce_window_exhausted(_after(1, 2, 3, 4), WINDOW)
    # Starts before or exactly at the window start belong to the previous window.
    assert not bounce_window_exhausted([*_after(-30, -1, 0), *_after(1, 2)], WINDOW)
    assert bounce_window_exhausted(iter(_after(1, 2, 3)), WINDOW)


# --- fork options --------------------------------------------------------------------------------

EXPECTED_KEYS: dict[tuple[ForkCause, bool], tuple[str, ...]] = {
    (ForkCause.ADJUDICATE_FORK, True): ("revise", "accept", "cancel"),
    (ForkCause.ADJUDICATE_FORK, False): ("revise", "accept", "cancel"),
    (ForkCause.FIX_WINDOW_EXHAUSTED, True): ("revise", "accept", "cancel"),
    (ForkCause.FIX_WINDOW_EXHAUSTED, False): ("revise", "cancel"),
    (ForkCause.PRODUCER_SCHEMA_EXHAUSTED, True): ("revise", "accept", "cancel"),
    (ForkCause.PRODUCER_SCHEMA_EXHAUSTED, False): ("revise", "cancel"),
    (ForkCause.PREFLIGHT_EXHAUSTED, True): ("revise", "cancel"),
    (ForkCause.PREFLIGHT_EXHAUSTED, False): ("revise", "cancel"),
    (ForkCause.CONDUCTOR_TRIAGE_SCHEMA, True): ("revise", "cancel"),
    (ForkCause.CONDUCTOR_TRIAGE_SCHEMA, False): ("revise", "cancel"),
    (ForkCause.CONDUCTOR_ADJUDICATE_SCHEMA, True): ("revise", "accept", "cancel"),
    (ForkCause.CONDUCTOR_ADJUDICATE_SCHEMA, False): ("revise", "accept", "cancel"),
}


def test_fork_causes_are_the_six_spec_codes() -> None:
    assert [cause.value for cause in ForkCause] == [f"F-C{n}" for n in range(1, 7)]
    assert {cause for cause, _ in EXPECTED_KEYS} == set(ForkCause)


@pytest.mark.parametrize(("case", "keys"), list(EXPECTED_KEYS.items()), ids=str)
def test_fork_options_for_every_cause(case: tuple[ForkCause, bool], keys: tuple[str, ...]) -> None:
    cause, verdict_reviews_latest = case
    options = fork_options(cause, verdict_reviews_latest)
    assert tuple(option.option_key for option in options) == keys
    assert [option.ordinal for option in options] == list(range(1, len(options) + 1))
    assert all(option.label.strip() for option in options)
    assert all(re.fullmatch(r"[A-Za-z0-9_-]{1,32}", option.option_key) for option in options)


def test_accept_is_never_offered_after_preflight_exhaustion() -> None:
    for flag in (True, False):
        keys = {o.option_key for o in fork_options(ForkCause.PREFLIGHT_EXHAUSTED, flag)}
        assert "accept" not in keys
