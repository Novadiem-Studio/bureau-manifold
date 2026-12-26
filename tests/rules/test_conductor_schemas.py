"""Conductor reply schemas and parsers (run-local AC-6; parser part of AC-18).

Each mode's provider-facing JSON schema string must agree with its strict pydantic model, and
every malformed or semantically wrong reply must raise `ConductorOutputError`.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic import BaseModel

from bureau.exceptions import ConductorOutputError
from bureau.rules.conductor_schemas import (
    ADJUDICATE_JSON_SCHEMA,
    CONVERSE_JSON_SCHEMA,
    ESCALATION_SIGNALS,
    TRIAGE_JSON_SCHEMA,
    AdjudicateReply,
    ConverseReply,
    FindingRoute,
    TriageReply,
    parse_adjudication,
    parse_converse,
    parse_triage,
)

_CONSTRAINT_KEYS = ("minimum", "maximum", "minLength", "maxLength", "maxItems")


def _field_view(schema: dict[str, Any], defs: dict[str, Any]) -> dict[str, Any]:
    """Reduce one property schema to the facts both sides must agree on.

    `enums` is the permitted-value set, so null stays a distinct member of it: the schema string
    writes a nullable enum as `enum: [..., None]`, pydantic as an enum branch beside a bare
    `{"type": "null"}` branch, and both must reduce to an enum set holding None.
    """
    enums: set[Any] = set()
    types: set[str] = set()
    constraints: dict[str, Any] = {}
    items: dict[str, Any] | None = None
    null_branch = False

    def walk(node: dict[str, Any]) -> None:
        nonlocal items, null_branch
        if "$ref" in node:
            walk(defs[node["$ref"].rsplit("/", 1)[-1]])
            return
        for branch in node.get("anyOf", []):
            walk(branch)
        declared = node.get("type")
        if isinstance(declared, list):
            types.update(declared)
        elif isinstance(declared, str):
            types.add(declared)
            null_branch = null_branch or (declared == "null" and "enum" not in node)
        for value in node.get("enum", []):
            enums.add(value)
        if "const" in node:
            enums.add(node["const"])
        for key in _CONSTRAINT_KEYS:
            if key in node:
                constraints[key] = node[key]
        if "items" in node:
            items = _field_view(node["items"], defs)

    walk(schema)
    if enums and null_branch:
        enums.add(None)
    return {"enums": enums, "types": types, "constraints": constraints, "items": items}


def _object_view(schema: dict[str, Any], defs: dict[str, Any]) -> dict[str, Any]:
    return {
        "required": set(schema.get("required", [])),
        "properties": {
            name: _field_view(prop, defs) for name, prop in schema["properties"].items()
        },
    }


def _model_view(model: type[BaseModel]) -> dict[str, Any]:
    generated = model.model_json_schema()
    return _object_view(generated, generated.get("$defs", {}))


@pytest.mark.parametrize(
    ("schema_text", "model", "path"),
    [
        (TRIAGE_JSON_SCHEMA, TriageReply, ()),
        (ADJUDICATE_JSON_SCHEMA, AdjudicateReply, ()),
        (ADJUDICATE_JSON_SCHEMA, FindingRoute, ("routes",)),
        (CONVERSE_JSON_SCHEMA, ConverseReply, ()),
    ],
)
def test_schema_string_agrees_with_model(
    schema_text: str, model: type[BaseModel], path: tuple[str, ...]
) -> None:
    schema = json.loads(schema_text)
    for name in path:
        schema = schema["properties"][name]["items"]
    assert schema["additionalProperties"] is False
    assert model.model_config.get("extra") == "forbid"
    assert model.model_config.get("strict") is True
    assert model.model_config.get("frozen") is True

    # A nested object (the `routes` items) reduces to its type here; its own row compares it.
    assert _object_view(schema, {}) == _model_view(model)


def test_every_field_is_required_with_no_model_default() -> None:
    for model in (TriageReply, FindingRoute, AdjudicateReply, ConverseReply):
        generated = model.model_json_schema()
        assert set(generated["required"]) == set(model.model_fields), model.__name__


def test_escalation_signals_are_the_nine_labels() -> None:
    assert sorted(ESCALATION_SIGNALS) == list(range(1, 10))
    assert ESCALATION_SIGNALS[7] == "unresolved blocker or exhausted revision cap"
    assert all(label.strip() for label in ESCALATION_SIGNALS.values())


# --- triage -------------------------------------------------------------------------------------


def test_triage_parses_a_fenced_reply_and_allows_zero_globs() -> None:
    reply = parse_triage('```json\n{"workflow": "execute-plan", "scope_globs": []}\n```')
    assert reply.workflow == "execute-plan"
    assert reply.scope_globs == []
    reply = parse_triage(json.dumps({"workflow": "feature", "scope_globs": ["src/**/*.py"]}))
    assert reply.scope_globs == ["src/**/*.py"]


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        '{"workflow": "feature", "scope_globs": []',
        json.dumps({"workflow": "feature", "scope_globs": [], "extra": 1}),
        json.dumps({"workflow": "build-review-cold", "scope_globs": []}),
        json.dumps({"workflow": "feature"}),
        json.dumps({"workflow": "feature", "scope_globs": ["/etc/passwd"]}),
        json.dumps({"workflow": "feature", "scope_globs": ["src/../secrets"]}),
        json.dumps({"workflow": "feature", "scope_globs": [" /etc/**"]}),
        json.dumps({"workflow": "feature", "scope_globs": [" src/**"]}),
        json.dumps({"workflow": "feature", "scope_globs": ["src/** "]}),
        json.dumps({"workflow": "feature", "scope_globs": ["src/**\t"]}),
        json.dumps({"workflow": "feature", "scope_globs": ["\nsrc/**"]}),
        json.dumps({"workflow": "feature", "scope_globs": ["   "]}),
        json.dumps({"workflow": "feature", "scope_globs": [""]}),
        json.dumps({"workflow": "feature", "scope_globs": ["a" * 201]}),
        json.dumps({"workflow": "feature", "scope_globs": [f"src/m{i}/**" for i in range(51)]}),
    ],
    ids=[
        "malformed-json",
        "truncated-json",
        "extra-key",
        "unknown-workflow",
        "missing-key",
        "absolute-glob",
        "dotdot-glob",
        "space-padded-absolute-glob",
        "leading-space-glob",
        "trailing-space-glob",
        "trailing-tab-glob",
        "leading-newline-glob",
        "blank-glob",
        "empty-glob",
        "glob-over-200",
        "over-50-globs",
    ],
)
def test_triage_rejects(raw: str) -> None:
    with pytest.raises(ConductorOutputError):
        parse_triage(raw)


def test_triage_accepts_the_limits_exactly() -> None:
    reply = parse_triage(
        json.dumps({"workflow": "feature", "scope_globs": [f"src/m{i}/**" for i in range(50)]})
    )
    assert len(reply.scope_globs) == 50
    assert parse_triage(json.dumps({"workflow": "feature", "scope_globs": ["a" * 200]}))


# --- adjudicate ---------------------------------------------------------------------------------


def _route(
    code: str, route: str, reason: str | None = None, signals: list[Any] | None = None
) -> dict[str, Any]:
    return {"code": code, "route": route, "overrule_reason": reason, "signals": signals or []}


def _adjudicate(*routes: dict[str, Any]) -> str:
    return json.dumps({"routes": list(routes)})


def test_adjudicate_parses_a_mixed_reply() -> None:
    reply = parse_adjudication(
        _adjudicate(
            _route("b1", "fix"),
            _route("b2", "overrule", reason="already covered by AC-3"),
            _route("b3", "fork", signals=[3, 7]),
        ),
        ["b1", "b2", "b3"],
    )
    assert [(r.code, r.route) for r in reply.routes] == [
        ("b1", "fix"),
        ("b2", "overrule"),
        ("b3", "fork"),
    ]
    assert reply.routes[1].overrule_reason == "already covered by AC-3"
    assert reply.routes[2].signals == [3, 7]


@pytest.mark.parametrize(
    "raw",
    [
        "{routes: []}",
        json.dumps({"routes": [], "notes": "x"}),
        json.dumps({"routes": [{**_route("b1", "fix"), "why": "x"}, _route("b2", "fix")]}),
        _adjudicate(_route("b1", "fix")),
        _adjudicate(_route("b1", "fix"), _route("b1", "fix"), _route("b2", "fix")),
        _adjudicate(_route("b1", "fix"), _route("b2", "fix"), _route("w1", "fix")),
        _adjudicate(_route("b1", "overrule"), _route("b2", "fix")),
        _adjudicate(_route("b1", "overrule", reason="   "), _route("b2", "fix")),
        _adjudicate(_route("b1", "fork"), _route("b2", "fix")),
        _adjudicate(_route("b1", "fork", signals=[0]), _route("b2", "fix")),
        _adjudicate(_route("b1", "fork", signals=[10]), _route("b2", "fix")),
        _adjudicate(_route("b1", "fix", signals=[12]), _route("b2", "fix")),
        _adjudicate(_route("b1", "fork", signals=[True]), _route("b2", "fix")),
        _adjudicate(_route("b1", "fork", signals=["3"]), _route("b2", "fix")),
        _adjudicate(_route("b1", "escalate"), _route("b2", "fix")),
    ],
    ids=[
        "malformed-json",
        "extra-top-level-key",
        "extra-route-key",
        "missed-blocker-code",
        "repeated-blocker-code",
        "code-not-a-blocker",
        "overrule-without-reason",
        "overrule-with-blank-reason",
        "fork-without-signals",
        "signal-zero",
        "signal-ten",
        "signal-out-of-range-on-fix",
        "signal-bool",
        "signal-string",
        "unknown-route",
    ],
)
def test_adjudicate_rejects(raw: str) -> None:
    with pytest.raises(ConductorOutputError):
        parse_adjudication(raw, ["b1", "b2"])


def test_adjudicate_with_no_blockers_accepts_only_empty_routes() -> None:
    assert parse_adjudication(_adjudicate(), []).routes == []
    with pytest.raises(ConductorOutputError):
        parse_adjudication(_adjudicate(_route("w1", "fix")), [])


# --- converse -----------------------------------------------------------------------------------


def test_converse_parses_an_answer_or_a_command() -> None:
    answer = parse_converse(
        json.dumps({"answer": "On prompts.", "command": None, "argument": None})
    )
    assert answer.answer == "On prompts."
    assert answer.command is None
    command = parse_converse(
        json.dumps({"answer": None, "command": "shift_workflow", "argument": "execute-plan"})
    )
    assert command.command == "shift_workflow"
    assert command.argument == "execute-plan"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        json.dumps({"answer": "hi", "command": None, "argument": None, "x": 1}),
        json.dumps({"answer": None, "command": None, "argument": None}),
        json.dumps({"answer": "hi", "command": "pause", "argument": None}),
        json.dumps({"answer": None, "command": "merge", "argument": None}),
        json.dumps({"answer": "hi", "command": None}),
    ],
    ids=[
        "empty",
        "extra-key",
        "neither",
        "both",
        "unknown-command",
        "missing-key",
    ],
)
def test_converse_rejects(raw: str) -> None:
    with pytest.raises(ConductorOutputError):
        parse_converse(raw)
