"""Pure rules for the optional spec intake interview (FR-11).

Slot normalisation, deterministic `spec.md` rendering and validation, the grill transition, and
the composition of the coder brief and cold `task.md`. No I/O; raises domain exceptions only.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, get_args

from bureau.exceptions import InvalidRequestError, SpecIncompleteError
from bureau.models import RunStatus

# The five slots in canonical order: the one list the MCP/REST argument types and the
# `interview_answer` schema enum are built from.
SpecSlot = Literal["outcome", "scope", "non_goals", "risk_surfaces", "acceptance_criteria"]
SPEC_SLOTS: tuple[str, ...] = get_args(SpecSlot)
SLOT_HEADINGS: Mapping[str, str] = {
    "outcome": "Outcome",
    "scope": "Scope",
    "non_goals": "Non-goals",
    "risk_surfaces": "Risk surfaces",
    "acceptance_criteria": "Acceptance criteria",
}

INTERVIEW_PHASE = "interview"
RATIFICATION_PHASE = "spec_ratification"
INTAKE_PHASES: frozenset[str] = frozenset({INTERVIEW_PHASE, RATIFICATION_PHASE})

SPEC_ARTIFACT_NAME = "spec.md"
MAX_SLOT_JSON_BYTES = 8000
MAX_QUESTION_JSON_BYTES = 2000

GRILL_OPTIONS: tuple[tuple[int, str, str], ...] = (
    (1, "approve", "Approve spec and start the build"),
    (2, "revise", "Reopen the interview to revise the spec"),
)

# CommonMark ATX H1/H2 (up to three leading spaces). `###`+, `#hashtag` and indented code stay.
HEADING_LINE = re.compile(r"^ {0,3}#{1,2}(?:\s|$)", re.MULTILINE)
# A setext underline turns the previous paragraph line into an H1/H2. Rejected wherever it
# appears, code fences included: the rule must not depend on a fence parser.
SETEXT_UNDERLINE = re.compile(r"^ {0,3}(?:=+|-+)[ \t]*$", re.MULTILINE)
# shortcut: headings inside an unclosed ``` or ~~~ fence, or nested in a container ("- ## X",
# "> ## X"), are not refused. That is a render-only limit: it changes how spec.md (and the issue
# body built from the approved brief) displays, never the five-section structure, because a bare
# H1/H2 line is already refused by `normalize_slot_value` and the operator reads the rendered spec
# before approving it. Upgrade with an opener/closer fence scanner if rendering starts to matter,
# not an odd-count rule.


def _normalize_newlines(value: str) -> str:
    return value.replace("\r\n", "\n").replace("\r", "\n").strip()


def _escaped_size(value: str) -> int:
    # The form the MCP server measures against RESULT_MAX_BYTES (stdlib default ensure_ascii),
    # quotes excluded: an upper bound on any client's request encoding of the same text.
    return len(json.dumps(value)) - 2


def normalize_slot_value(value: str) -> str:
    normalized = _normalize_newlines(value)
    if not normalized:
        raise InvalidRequestError("slot value cannot be blank")
    if _escaped_size(normalized) > MAX_SLOT_JSON_BYTES:
        raise InvalidRequestError("slot value is too large")
    if HEADING_LINE.search(normalized) is not None:
        raise InvalidRequestError("slot value cannot contain an H1 or H2 heading line")
    if SETEXT_UNDERLINE.search(normalized) is not None:
        raise InvalidRequestError("slot value cannot contain a setext underline line")
    return normalized


def normalize_turn_question(question: str) -> str:
    normalized = _normalize_newlines(question)
    if _escaped_size(normalized) > MAX_QUESTION_JSON_BYTES:
        raise InvalidRequestError("question is too large")
    return normalized


def missing_slots(present_keys: Iterable[str]) -> tuple[str, ...]:
    present = set(present_keys)
    return tuple(slot for slot in SPEC_SLOTS if slot not in present)


def _require_single_line(value: str, what: str) -> None:
    if "\r" in value or "\n" in value:
        raise InvalidRequestError(f"{what} must be a single line")


def render_spec_markdown(
    title: str,
    run_slug: str,
    project_slug: str,
    slots: Mapping[str, str],
) -> str:
    _require_single_line(title, "title")
    _require_single_line(run_slug, "run slug")
    _require_single_line(project_slug, "project slug")
    if missing_slots(slots.keys()):
        raise SpecIncompleteError("every spec slot needs an answer")
    parts = [
        f"# Spec: {title}",
        f"- Run slug: {run_slug}\n- Project slug: {project_slug}",
    ]
    for slot in SPEC_SLOTS:
        parts.append(f"## {SLOT_HEADINGS[slot]}")
        parts.append(slots[slot])
    return "\n\n".join(parts) + "\n"


def _heading_level(line: str) -> int:
    stripped = line.lstrip(" ")
    return len(stripped) - len(stripped.lstrip("#"))


def validate_spec_markdown(text: str) -> None:
    if SETEXT_UNDERLINE.search(text) is not None:
        raise InvalidRequestError("spec contains a setext heading underline")
    lines = text.split("\n")
    h1_indexes: list[int] = []
    h2_lines: list[str] = []
    for idx, line in enumerate(lines):
        if HEADING_LINE.match(line) is None:
            continue
        if _heading_level(line) == 1:
            h1_indexes.append(idx)
        else:
            h2_lines.append(line)
    if h1_indexes != [0]:
        raise InvalidRequestError("spec must have exactly one H1 heading, on its first line")
    expected = [f"## {SLOT_HEADINGS[slot]}" for slot in SPEC_SLOTS]
    if h2_lines != expected:
        raise InvalidRequestError("spec must have exactly the five section headings in order")


def grill_question(version_no: int) -> str:
    return (
        f"Ratify spec.md v{version_no} before any build worker starts?"
        " approve starts the build; revise reopens the interview."
    )


@dataclass(frozen=True)
class GrillTransition:
    decision: str
    enqueue: bool
    run_status: RunStatus
    run_phase: str


def grill_transition(decision: str) -> GrillTransition:
    key = decision.strip().lower()
    if key == "approve":
        return GrillTransition(
            decision="approve", enqueue=True, run_status="queued", run_phase="queued"
        )
    if key == "revise":
        return GrillTransition(
            decision="revise",
            enqueue=False,
            run_status="awaiting_human",
            run_phase=INTERVIEW_PHASE,
        )
    raise InvalidRequestError("grill decision must be approve or revise")


def format_turn_provenance(question: str, answers: Mapping[str, str]) -> str:
    parts: list[str] = []
    if question:
        parts.append(f"Q: {question}")
    for key, value in answers.items():
        parts.append(f"A [{key}]:\n{value}")
    return "\n\n".join(parts)


def compose_task_brief(spec_text: str | None, notes: Sequence[str]) -> str:
    if spec_text is None:
        return "\n\n".join(notes)
    return "\n\n".join([spec_text.strip(), *notes])


def compose_cold_task_md(title: str, spec_text: str | None, notes: Sequence[str]) -> str:
    if spec_text is None:
        return f"# {title}\n\n{compose_task_brief(None, notes)}\n"
    # The spec's own `# Spec: <title>` is the only H1; a second `# <title>` would duplicate it.
    return compose_task_brief(spec_text, notes) + "\n"
