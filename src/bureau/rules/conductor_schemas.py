"""Strict reply schemas and parsers for the stateless Conductor modes (FR-3).

Each mode (`triage`, `adjudicate`, `converse`) has a JSON schema string handed to the provider and
a strict frozen pydantic model plus semantic checks used to parse the reply. The schema string
cannot express the cross-field rules (exactly-once blocker routing, overrule reasons, fork
signals, exactly one of answer / command), so the parsers enforce them. Every failure raises
`ConductorOutputError`, which the planning driver treats as bounded rework.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Collection, Mapping
from types import MappingProxyType
from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from bureau.exceptions import ConductorOutputError
from bureau.rules.verdict import _strip_optional_json_fence

MAX_SCOPE_GLOBS: Final = 50
MAX_SCOPE_GLOB_CHARS: Final = 200
MIN_SIGNAL: Final = 1
MAX_SIGNAL: Final = 9

ESCALATION_SIGNALS: Final[Mapping[int, str]] = MappingProxyType(
    {
        1: "blocker fix looks wrong or thin",
        2: "scope change with material cost",
        3: "two valid designs, the tradeoff is the operator's",
        4: "touches a system marked sensitive",
        5: "production or externally visible action",
        6: "destructive, access, billing or security risk",
        7: "unresolved blocker or exhausted revision cap",
        8: "unexpected scope expansion",
        9: "spec-compliant but over-engineered path",
    }
)

TriageWorkflow = Literal["feature", "execute-plan"]
RouteKind = Literal["fix", "overrule", "fork"]
ConverseCommand = Literal["pause", "resume", "cancel", "set_full_tilt", "shift_workflow"]
Signal = Annotated[int, Field(ge=MIN_SIGNAL, le=MAX_SIGNAL)]

_STRICT = ConfigDict(extra="forbid", strict=True, frozen=True)


class TriageReply(BaseModel):
    model_config = _STRICT

    workflow: TriageWorkflow
    scope_globs: list[Annotated[str, Field(min_length=1, max_length=MAX_SCOPE_GLOB_CHARS)]] = Field(
        max_length=MAX_SCOPE_GLOBS
    )


class FindingRoute(BaseModel):
    model_config = _STRICT

    code: str = Field(min_length=1)
    route: RouteKind
    overrule_reason: str | None
    signals: list[Signal]


class AdjudicateReply(BaseModel):
    model_config = _STRICT

    routes: list[FindingRoute]


class ConverseReply(BaseModel):
    model_config = _STRICT

    answer: str | None
    command: ConverseCommand | None
    argument: str | None


def _schema(document: dict[str, object]) -> str:
    return json.dumps(document, separators=(",", ":"))


TRIAGE_JSON_SCHEMA: Final[str] = _schema(
    {
        "type": "object",
        "additionalProperties": False,
        "required": ["workflow", "scope_globs"],
        "properties": {
            "workflow": {"type": "string", "enum": ["feature", "execute-plan"]},
            "scope_globs": {
                "type": "array",
                "maxItems": MAX_SCOPE_GLOBS,
                "items": {"type": "string", "minLength": 1, "maxLength": MAX_SCOPE_GLOB_CHARS},
            },
        },
    }
)

ADJUDICATE_JSON_SCHEMA: Final[str] = _schema(
    {
        "type": "object",
        "additionalProperties": False,
        "required": ["routes"],
        "properties": {
            "routes": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["code", "route", "overrule_reason", "signals"],
                    "properties": {
                        "code": {"type": "string", "minLength": 1},
                        "route": {"type": "string", "enum": ["fix", "overrule", "fork"]},
                        "overrule_reason": {"type": ["string", "null"]},
                        "signals": {
                            "type": "array",
                            "items": {
                                "type": "integer",
                                "minimum": MIN_SIGNAL,
                                "maximum": MAX_SIGNAL,
                            },
                        },
                    },
                },
            },
        },
    }
)

CONVERSE_JSON_SCHEMA: Final[str] = _schema(
    {
        "type": "object",
        "additionalProperties": False,
        "required": ["answer", "command", "argument"],
        "properties": {
            "answer": {"type": ["string", "null"]},
            "command": {
                "type": ["string", "null"],
                "enum": ["pause", "resume", "cancel", "set_full_tilt", "shift_workflow", None],
            },
            "argument": {"type": ["string", "null"]},
        },
    }
)


def _decode[ModelT: BaseModel](raw: str, model: type[ModelT], mode: str) -> ModelT:
    try:
        decoded = json.loads(_strip_optional_json_fence(raw))
    except ValueError as exc:
        raise ConductorOutputError(f"conductor {mode} reply is not valid JSON") from exc
    try:
        return model.model_validate(decoded)
    except ValidationError as exc:
        raise ConductorOutputError(f"conductor {mode} reply failed schema validation") from exc


def parse_triage(raw: str) -> TriageReply:
    """Parse a triage reply; zero globs is valid, a blank, padded, absolute or `..` glob is not."""
    reply = _decode(raw, TriageReply, "triage")
    for glob in reply.scope_globs:
        if not glob.strip():
            raise ConductorOutputError("triage scope glob is blank")
        # Reject padding outright so " /etc/**" cannot slip past the absolute check below.
        if glob != glob.strip():
            raise ConductorOutputError("triage scope glob has leading or trailing whitespace")
        if glob.startswith("/"):
            raise ConductorOutputError("triage scope glob is absolute")
        if ".." in glob:
            raise ConductorOutputError("triage scope glob contains '..'")
    return reply


def parse_adjudication(raw: str, blocker_codes: Collection[str]) -> AdjudicateReply:
    """Parse an adjudicate reply that must route every blocker code exactly once."""
    reply = _decode(raw, AdjudicateReply, "adjudicate")
    counts = Counter(route.code for route in reply.routes)
    repeated = sorted(code for code, n in counts.items() if n > 1)
    if repeated:
        raise ConductorOutputError(f"adjudicate routed a code more than once: {repeated}")
    expected = set(blocker_codes)
    missing = sorted(expected - counts.keys())
    extra = sorted(counts.keys() - expected)
    if missing or extra:
        raise ConductorOutputError(
            f"adjudicate routes do not match the blocker codes (missing={missing}, extra={extra})"
        )
    for route in reply.routes:
        if route.route == "overrule" and (
            route.overrule_reason is None or not route.overrule_reason.strip()
        ):
            raise ConductorOutputError(f"overrule of {route.code} has no reason")
        if route.route == "fork" and not route.signals:
            raise ConductorOutputError(f"fork of {route.code} has no escalation signal")
    return reply


def parse_converse(raw: str) -> ConverseReply:
    """Parse a converse reply holding exactly one of an answer or a command."""
    reply = _decode(raw, ConverseReply, "converse")
    if (reply.answer is None) == (reply.command is None):
        raise ConductorOutputError("converse reply must hold exactly one of answer and command")
    return reply
