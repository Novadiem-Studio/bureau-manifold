"""Pure rules for the `feature` and `execute-plan` planning workflows (run-local R-8, D-4, D-13).

Planning phase names, the bounce limits, the producer reply schemas and parsers, the producer
prompt builders and the fork helpers. No I/O; parsers raise `ProducerOutputError`, which the
planning driver treats as bounded rework.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Final, assert_never

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from bureau.exceptions import ProducerOutputError
from bureau.models import CheckpointOption
from bureau.rules import ast_preflight
from bureau.rules.conductor_schemas import TriageWorkflow

PHASE_QUEUED: Final = "queued"
PHASE_TRIAGE: Final = "triage"
PHASE_AWAITING_TRIAGE_DECISION: Final = "awaiting_triage_decision"
PHASE_AWAITING_TRIAGE_FORK: Final = "awaiting_triage_fork"
PHASE_ANALYSIS: Final = "analysis"
PHASE_AWAITING_ANALYSIS_FORK: Final = "awaiting_analysis_fork"
PHASE_ARCHITECTURE: Final = "architecture"
PHASE_AWAITING_DESIGN_MODEL: Final = "awaiting_design_model"
PHASE_SPEC_PLAN_REVIEW: Final = "spec_plan_review"
PHASE_AWAITING_SPEC_PLAN_FORK: Final = "awaiting_spec_plan_fork"
PHASE_PROMPTS: Final = "prompts"
PHASE_PROMPTS_REVIEW: Final = "prompts_review"
PHASE_AWAITING_PROMPTS_FORK: Final = "awaiting_prompts_fork"
PHASE_PLANNING_COMPLETE: Final = "planning_complete"
PLANNING_PHASES: Final[tuple[str, ...]] = (
    PHASE_QUEUED,
    PHASE_TRIAGE,
    PHASE_AWAITING_TRIAGE_DECISION,
    PHASE_AWAITING_TRIAGE_FORK,
    PHASE_ANALYSIS,
    PHASE_AWAITING_ANALYSIS_FORK,
    PHASE_ARCHITECTURE,
    PHASE_AWAITING_DESIGN_MODEL,
    PHASE_SPEC_PLAN_REVIEW,
    PHASE_AWAITING_SPEC_PLAN_FORK,
    PHASE_PROMPTS,
    PHASE_PROMPTS_REVIEW,
    PHASE_AWAITING_PROMPTS_FORK,
    PHASE_PLANNING_COMPLETE,
)

MAX_PLANNING_BOUNCES: Final = 2
CONDUCTOR_ATTEMPTS: Final = 3
MAX_ARTIFACT_CHARS: Final = 200_000

# shortcut: a local copy of the cold verdict fence rule (bureau.rules.verdict keeps its helper
# private); share one public helper if a third parser needs it.
_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*\n(.*?)\n\s*```\s*$", re.DOTALL)

_STRICT = ConfigDict(extra="forbid", strict=True, frozen=True)
ArtifactText = Annotated[str, Field(min_length=1, max_length=MAX_ARTIFACT_CHARS)]


class AnalizerReply(BaseModel):
    model_config = _STRICT

    spec_md: ArtifactText


class ArchitectReply(BaseModel):
    model_config = _STRICT

    spec_md: ArtifactText
    plan_md: ArtifactText


class SpellwrightReply(BaseModel):
    model_config = _STRICT

    prompts_md: ArtifactText


def _reply_schema(keys: Sequence[str]) -> str:
    text = {"type": "string", "minLength": 1, "maxLength": MAX_ARTIFACT_CHARS}
    return json.dumps(
        {
            "type": "object",
            "additionalProperties": False,
            "required": list(keys),
            "properties": {key: text for key in keys},
        },
        separators=(",", ":"),
    )


ANALIZER_KEYS: Final[tuple[str, ...]] = ("spec_md",)
ARCHITECT_KEYS: Final[tuple[str, ...]] = ("spec_md", "plan_md")
SPELLWRIGHT_KEYS: Final[tuple[str, ...]] = ("prompts_md",)

ANALIZER_JSON_SCHEMA: Final[str] = _reply_schema(ANALIZER_KEYS)
ARCHITECT_JSON_SCHEMA: Final[str] = _reply_schema(ARCHITECT_KEYS)
SPELLWRIGHT_JSON_SCHEMA: Final[str] = _reply_schema(SPELLWRIGHT_KEYS)

# Fixed messages only: they become rework notes, so they never carry the reply or pydantic text.
_VALIDATION_MESSAGES: Final[dict[str, str]] = {
    "missing": "is missing a required key",
    "extra_forbidden": "has a key outside the schema",
    "string_too_short": "has an empty text field",
    "string_too_long": f"has a text field over {MAX_ARTIFACT_CHARS} characters",
    "string_type": "has a text field that is not a string",
    "model_type": "is not a JSON object",
}


def _parse[ReplyT: BaseModel](raw: str, model: type[ReplyT], role: str) -> ReplyT:
    match = _FENCE_RE.match(raw)
    cleaned = match.group(1) if match is not None else raw
    try:
        decoded = json.loads(cleaned)
    except (ValueError, RecursionError) as exc:
        # Deep nesting makes the decoder raise RecursionError, which is not a ValueError.
        raise ProducerOutputError(f"{role} reply is not valid JSON") from exc
    try:
        reply = model.model_validate(decoded)
    except ValidationError as exc:
        kind = exc.errors()[0]["type"]
        detail = _VALIDATION_MESSAGES.get(kind, "failed schema validation")
        raise ProducerOutputError(f"{role} reply {detail}") from exc
    for key, value in reply.model_dump().items():
        if not str(value).strip():
            raise ProducerOutputError(f"{role} reply `{key}` is blank")
    return reply


def parse_analizer_reply(raw: str) -> AnalizerReply:
    return _parse(raw, AnalizerReply, "analizer")


def parse_architect_reply(raw: str) -> ArchitectReply:
    return _parse(raw, ArchitectReply, "architect")


def parse_spellwright_reply(raw: str) -> SpellwrightReply:
    return _parse(raw, SpellwrightReply, "spellwright")


_READ_ONLY_NOTE = (
    "Your working directory is a read-only checkout of the repository. You can explore it with"
    " Read, Glob and Grep; you cannot write files, so return every artifact in your reply."
)


def _section(heading: str, body: str) -> str:
    return f"=== {heading} ===\n{body.rstrip()}\n"


def _artifact(name: str, text: str | None) -> str:
    if text is None:
        return _section(f"latest {name}", "None yet: write it from scratch.")
    return _section(f"latest {name}", f"<<<BEGIN {name}>>>\n{text}\n<<<END {name}>>>")


def _compose(
    *,
    intro: str,
    title: str,
    brief: str | None,
    scope_globs: Sequence[str],
    rework_notes: Sequence[str],
    artifacts: Sequence[tuple[str, str | None]],
    reply_keys: Sequence[str],
) -> str:
    brief_text = brief if brief is not None and brief.strip() else title
    scope = "\n".join(f"- `{glob}`" for glob in scope_globs) if scope_globs else "whole repository"
    notes = (
        "\n\n".join(f"Note {n}:\n{note}" for n, note in enumerate(rework_notes, start=1))
        if rework_notes
        else "None: this is the first round."
    )
    keys = ", ".join(f"`{key}`" for key in reply_keys)
    parts = [
        intro,
        _READ_ONLY_NOTE,
        "",
        _section("run title", title),
        _section("brief", brief_text),
        _section("scope (repo-relative globs)", scope),
        _section("rework notes", notes),
        *(_artifact(name, text) for name, text in artifacts),
        _section("preflight contract", ast_preflight.contract_text()),
        _section(
            "reply",
            f"Return ONLY a single JSON object (no prose) with exactly these keys: {keys}. Each"
            " value is the complete Markdown text of that artifact, not blank and at most"
            f" {MAX_ARTIFACT_CHARS} characters. A rework returns the whole revised artifact,"
            " never a diff.",
        ),
    ]
    return "\n".join(parts)


def build_analizer_prompt(
    *,
    title: str,
    brief: str | None,
    scope_globs: Sequence[str],
    rework_notes: Sequence[str],
    spec_md: str | None,
) -> str:
    return _compose(
        intro=(
            "You are Analizer 2000, the requirements analyst. Write the run's `spec.md`:"
            " requirements, testable acceptance criteria and edge cases for the brief below."
            " Ask no questions. Where the brief is thin, state your assumptions in `spec.md`."
        ),
        title=title,
        brief=brief,
        scope_globs=scope_globs,
        rework_notes=rework_notes,
        artifacts=(("spec.md", spec_md),),
        reply_keys=ANALIZER_KEYS,
    )


def build_architect_prompt(
    *,
    workflow: TriageWorkflow,
    title: str,
    brief: str | None,
    scope_globs: Sequence[str],
    rework_notes: Sequence[str],
    spec_md: str | None,
    plan_md: str | None,
) -> str:
    if workflow == "execute-plan":
        source = (
            " The brief is the plan document: either its text, or a repo-relative path to read"
            " from the checkout. Turn that plan into `spec.md` and `plan.md`."
        )
    else:
        source = " Build on the analyst's `spec.md` and write the phased `plan.md`."
    return _compose(
        intro=(
            "You are The Architect. Return the run's `spec.md` and its phased `plan.md`."
            f"{source} Design within the existing stack and the simplest model that meets the"
            " requirements."
        ),
        title=title,
        brief=brief,
        scope_globs=scope_globs,
        rework_notes=rework_notes,
        artifacts=(("spec.md", spec_md), ("plan.md", plan_md)),
        reply_keys=ARCHITECT_KEYS,
    )


def build_spellwright_prompt(
    *,
    title: str,
    brief: str | None,
    scope_globs: Sequence[str],
    rework_notes: Sequence[str],
    spec_md: str | None,
    plan_md: str | None,
    prompts_md: str | None,
) -> str:
    return _compose(
        intro=(
            "You are The Spellwright. Turn the approved `spec.md` and `plan.md` into"
            " `prompts.md`: scoped build prompts, each naming its coder, files, scope and an"
            " exact green checkpoint, buildable without reading the other prompts."
        ),
        title=title,
        brief=brief,
        scope_globs=scope_globs,
        rework_notes=rework_notes,
        artifacts=(("spec.md", spec_md), ("plan.md", plan_md), ("prompts.md", prompts_md)),
        reply_keys=SPELLWRIGHT_KEYS,
    )


def bounce_window_exhausted(spawn_starts: Iterable[datetime], window_start: datetime) -> bool:
    """True when `1 + MAX_PLANNING_BOUNCES` or more spawns started strictly after `window_start`."""
    started = sum(1 for start in spawn_starts if start > window_start)
    return started >= 1 + MAX_PLANNING_BOUNCES


class ForkCause(StrEnum):
    """Why a planning stage parks at a `genuine_fork` (spec "Fork causes")."""

    ADJUDICATE_FORK = "F-C1"
    FIX_WINDOW_EXHAUSTED = "F-C2"
    PRODUCER_SCHEMA_EXHAUSTED = "F-C3"
    PREFLIGHT_EXHAUSTED = "F-C4"
    CONDUCTOR_TRIAGE_SCHEMA = "F-C5"
    CONDUCTOR_ADJUDICATE_SCHEMA = "F-C6"


_REVISE: Final = ("revise", "Revise: rerun this stage")
_ACCEPT: Final = ("accept", "Accept: overrule the open blockers and continue")
_CANCEL: Final = ("cancel", "Cancel the run")


def fork_options(cause: ForkCause, verdict_reviews_latest: bool) -> tuple[CheckpointOption, ...]:
    """Options for a fork, computed once at open; `accept` only where the spec allows it."""
    match cause:
        case ForkCause.ADJUDICATE_FORK | ForkCause.CONDUCTOR_ADJUDICATE_SCHEMA:
            entries = [_REVISE, _ACCEPT, _CANCEL]
        case ForkCause.FIX_WINDOW_EXHAUSTED | ForkCause.PRODUCER_SCHEMA_EXHAUSTED:
            entries = [_REVISE, _ACCEPT, _CANCEL] if verdict_reviews_latest else [_REVISE, _CANCEL]
        case ForkCause.PREFLIGHT_EXHAUSTED | ForkCause.CONDUCTOR_TRIAGE_SCHEMA:
            entries = [_REVISE, _CANCEL]
        case _:
            assert_never(cause)
    return tuple(
        CheckpointOption(ordinal=n, option_key=key, label=label)
        for n, (key, label) in enumerate(entries, start=1)
    )
