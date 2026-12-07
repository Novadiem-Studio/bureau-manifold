"""Optional spec intake interview over the bare-root MCP endpoint and REST (FR-11, S-1).

Pins, through the public surfaces (`POST /` and `/v1/*`):
- an interview run holds zero worker jobs until its grill checkpoint is approved (AC-1, AC-2);
- `run_create` stays the direct path: one job at once, no checkpoint, no decisions (AC-3);
- wrong-phase and incomplete-spec errors are fixed strings that never echo input (AC-5);
- five slots at the byte cap fit the request and result limits, one byte over does not (AC-15);
- an interview started on one surface finishes on the other (AC-8);
- external context reaches the caller on both surfaces, with the bridge run in a worker thread
  (AC-9 surface half).

The Postgres-backed cases skip without a local Postgres 17 and run in PR CI. The `_FakeStore`
cases at the bottom run anywhere and cover the surface wiring (bridge threading, error mapping,
the byte-cap pre-store refusal) without a database.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, cast, get_args

import mcp_types as types
import psycopg
import pytest
from fastapi.testclient import TestClient
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel.server import Server

from bureau.api.app import create_app
from bureau.api.mcp_server import tools
from bureau.exceptions import WrongPhaseError
from bureau.models import Project, Run, RunDecision
from bureau.providers.external_context import (
    ExternalContextBridge,
    McpExternalContextBridge,
)
from bureau.repositories.postgres import PostgresStore
from bureau.repositories.protocols import Store
from bureau.rules.interview import SPEC_SLOTS

Context = ServerRequestContext[Any, Any]

BASE_URL = "https://mcp.thebureau.invalid"
PROJECT = "atlas-service"
REPO = "acme-org/atlas-service"
STUB_TEXT = "atlas keeps ledgers in UTC; exports ran nightly in the old system"
MCP_HEADERS = {
    "accept": "application/json, text/event-stream",
    "content-type": "application/json",
}
NOW = datetime(2026, 12, 7, tzinfo=UTC)


# --- helpers ---------------------------------------------------------------------------------


def _mcp_call(
    client: TestClient,
    method: str,
    params: dict[str, Any] | None = None,
    *,
    req_id: int = 1,
) -> dict[str, Any]:
    body: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        body["params"] = params
    resp = client.post("/", content=json.dumps(body), headers=MCP_HEADERS)
    assert resp.status_code == 200, f"HTTP {resp.status_code}: {resp.text}"
    parsed: dict[str, Any] = resp.json()
    return parsed


def _tool(client: TestClient, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = _mcp_call(
        client, "tools/call", {"name": name, "arguments": arguments}
    )["result"]
    return result


def _ok(client: TestClient, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    result = _tool(client, name, arguments)
    assert result.get("isError") is not True, json.dumps(result)[:500]
    content: dict[str, Any] = result["structuredContent"]
    return content


def _decide(client: TestClient, checkpoint_id: int, decision: str) -> dict[str, Any]:
    return _ok(client, "checkpoint_decide", {"checkpoint_id": checkpoint_id, "decision": decision})


def _assert_tool_error(result: dict[str, Any], code: str) -> None:
    assert result["isError"] is True
    assert result["structuredContent"] == {"error": code}


def _answers(pairs: Sequence[tuple[str, str]]) -> list[dict[str, str]]:
    return [{"slot": slot, "value": value} for slot, value in pairs]


def _all_slots(suffix: str = "") -> list[dict[str, str]]:
    return _answers([(slot, f"{slot} answer{suffix}") for slot in SPEC_SLOTS])


def _count(dsn: str, sql: str, params: tuple[object, ...]) -> int:
    with psycopg.connect(dsn) as conn:
        row = conn.execute(sql, params).fetchone()
    assert row is not None
    return int(row[0])


def _jobs(dsn: str, run_id: int, statuses: tuple[str, ...] = ("pending", "leased")) -> int:
    return _count(
        dsn,
        "select count(*) from bureau.worker_jobs where run_id = %s and status = any(%s)",
        (run_id, list(statuses)),
    )


def _interview_turns(dsn: str, run_id: int) -> int:
    return _count(
        dsn,
        "select count(*) from bureau.commands where run_id = %s and kind = 'interview_turn'",
        (run_id,),
    )


def _start_args(slug: str) -> dict[str, Any]:
    return {
        "slug": slug,
        "project_slug": PROJECT,
        "title": "Usage export",
        "initial_prompt": "Export nightly usage reports.",
    }


def _register_project(client: TestClient) -> None:
    _ok(client, "project_upsert", {"slug": PROJECT, "github_repo": REPO})


def _stub_server(*, mode: str = "ok") -> Server[Any]:
    """An in-process external context server: `context_fetch` answers STUB_TEXT or fails."""
    listing = types.ListToolsResult(
        tools=[types.Tool(name="context_fetch", input_schema={"type": "object"})]
    )

    async def on_list_tools(
        ctx: Context, params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        _ = (ctx, params)
        return listing

    async def on_call_tool(
        ctx: Context, params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        _ = (ctx, params)
        if mode == "raise":
            raise RuntimeError("stub handler failure")
        return types.CallToolResult(content=[types.TextContent(text=STUB_TEXT)])

    return Server(
        "external-context-stub",
        version="0",
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )


# --- S-1: zero jobs until grill approve; run_create unchanged -----------------------------------


@pytest.mark.postgres
def test_interview_finish_enqueues_zero_jobs_until_grill_approve(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    dsn = migrated_db_urls["owner"]
    slug = "20261207-interview-zero-jobs"
    with TestClient(create_app(store), base_url=BASE_URL) as client:
        _register_project(client)

        started = _ok(client, "interview_start", _start_args(slug))
        run_id = started["run"]["id"]
        assert (started["run"]["status"], started["run"]["phase"]) == (
            "awaiting_human",
            "interview",
        )
        assert started["missing_slots"] == list(SPEC_SLOTS)
        assert started["external_context"] == {
            "configured": False,
            "text": None,
            "truncated": False,
        }
        assert _jobs(dsn, run_id) == 0

        turns = [
            [("outcome", "Nightly usage export"), ("scope", "scope first draft")],
            [
                ("non_goals", "No billing changes"),
                ("risk_surfaces", "S2 data export"),
                ("scope", "CSV export of usage rows"),  # overwrites the first draft
            ],
            [("acceptance_criteria", "A CSV lands in the bucket every night")],
        ]
        reply: dict[str, Any] = {}
        for turn in turns:
            reply = _ok(
                client,
                "interview_answer",
                {"run_slug": slug, "answers": _answers(turn), "question": "What else?"},
            )
            assert _jobs(dsn, run_id) == 0
        assert reply["missing_slots"] == []

        finished = _ok(client, "interview_finish", {"run_slug": slug})
        assert _jobs(dsn, run_id) == 0

        with psycopg.connect(dsn) as conn:
            rows = conn.execute(
                "select decision_key, decision_value from bureau.run_decisions where run_id = %s",
                (run_id,),
            ).fetchall()
        assert dict(rows) == {
            "outcome": "Nightly usage export",
            "scope": "CSV export of usage rows",
            "non_goals": "No billing changes",
            "risk_surfaces": "S2 data export",
            "acceptance_criteria": "A CSV lands in the bucket every night",
        }
        assert len(rows) == 5
        assert _interview_turns(dsn, run_id) == 3

        spec = finished["spec"]
        assert (spec["kind"], spec["name"], spec["version_no"]) == ("spec", "spec.md", 1)
        assert "CSV export of usage rows" in spec["content_text"]
        assert "scope first draft" not in spec["content_text"]
        assert _count(
            dsn,
            "select count(*) from bureau.artifact_versions"
            " where run_id = %s and kind = 'spec' and name = 'spec.md' and version_no = 1",
            (run_id,),
        ) == 1

        cp = finished["checkpoint"]
        assert (cp["kind"], cp["status"]) == ("grill", "open")
        assert [o["option_key"] for o in cp["options"]] == ["approve", "revise"]
        assert cp["artifact_version_id"] == spec["id"]
        assert _count(
            dsn,
            "select count(*) from bureau.checkpoints"
            " where run_id = %s and kind = 'grill' and status = 'open'",
            (run_id,),
        ) == 1
        assert (finished["run"]["status"], finished["run"]["phase"]) == (
            "awaiting_human",
            "spec_ratification",
        )

        decided = _decide(client, cp["id"], "approve")
        assert decided["applied"] is True
        run = _ok(client, "run_get", {"run_slug": slug})["run"]
        assert (run["status"], run["phase"]) == ("queued", "queued")
        assert _jobs(dsn, run_id, ("pending",)) == 1

        replay = _decide(client, cp["id"], "approve")
        assert replay["applied"] is False
        assert _jobs(dsn, run_id) == 1


@pytest.mark.postgres
def test_run_create_direct_path_enqueues_without_interview_or_grill(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    dsn = migrated_db_urls["owner"]
    with TestClient(create_app(store), base_url=BASE_URL) as client:
        _register_project(client)

        via_mcp = _ok(
            client,
            "run_create",
            {
                "slug": "20261207-direct-mcp",
                "project_slug": PROJECT,
                "title": "Add multiply helper",
                "initial_prompt": "Add multiply(a, b).",
            },
        )["run"]
        resp = client.post(
            "/v1/runs",
            json={
                "slug": "20261207-direct-rest",
                "project_slug": PROJECT,
                "title": "Add divide helper",
                "initial_prompt": "Add divide(a, b).",
            },
        )
        assert resp.status_code == 201
        via_rest = resp.json()["run"]

        for run in (via_mcp, via_rest):
            assert (run["status"], run["phase"]) == ("queued", "queued")
            assert _jobs(dsn, run["id"], ("pending",)) == 1
            assert _jobs(dsn, run["id"]) == 1
            assert _count(
                dsn, "select count(*) from bureau.checkpoints where run_id = %s", (run["id"],)
            ) == 0
            assert _count(
                dsn, "select count(*) from bureau.run_decisions where run_id = %s", (run["id"],)
            ) == 0
            assert _interview_turns(dsn, run["id"]) == 0


# --- AC-5 surface half: fixed-string errors; hold refused; approve after cancel -----------------


@pytest.mark.postgres
def test_interview_wrong_phase_and_incomplete_errors_are_fixed_strings(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    dsn = migrated_db_urls["owner"]
    sentinel = "SENTINEL-caller-text-5521"
    slug = "20261207-errors-interview"
    direct_slug = "20261207-errors-direct"
    with TestClient(create_app(store), base_url=BASE_URL) as client:
        _register_project(client)
        _ok(client, "interview_start", _start_args(slug))
        _ok(
            client,
            "interview_answer",
            {"run_slug": slug, "answers": _answers([("outcome", sentinel)]), "question": sentinel},
        )

        # Incomplete spec: MCP and REST.
        incomplete = _tool(client, "interview_finish", {"run_slug": slug})
        _assert_tool_error(incomplete, "spec_incomplete")
        assert sentinel not in json.dumps(incomplete)
        rest_incomplete = client.post(f"/v1/interviews/{slug}/finish")
        assert rest_incomplete.status_code == 400
        assert rest_incomplete.json() == {"error": "spec_incomplete"}

        # Wrong phase: interview calls against a run_create run.
        _ok(
            client,
            "run_create",
            {"slug": direct_slug, "project_slug": PROJECT, "title": "Direct run"},
        )
        wrong_answer = _tool(
            client,
            "interview_answer",
            {"run_slug": direct_slug, "answers": _answers([("scope", sentinel)])},
        )
        _assert_tool_error(wrong_answer, "wrong_phase")
        assert sentinel not in json.dumps(wrong_answer)
        wrong_finish = _tool(client, "interview_finish", {"run_slug": direct_slug})
        _assert_tool_error(wrong_finish, "wrong_phase")
        rest_answer = client.post(
            f"/v1/interviews/{direct_slug}/answers",
            json={"answers": _answers([("scope", sentinel)])},
        )
        assert rest_answer.status_code == 409
        assert rest_answer.json() == {"error": "wrong_phase"}
        rest_finish = client.post(f"/v1/interviews/{direct_slug}/finish")
        assert rest_finish.status_code == 409
        assert rest_finish.json() == {"error": "wrong_phase"}

        # A grill checkpoint takes approve or revise only.
        _ok(client, "interview_answer", {"run_slug": slug, "answers": _all_slots()})
        cp = _ok(client, "interview_finish", {"run_slug": slug})["checkpoint"]
        _assert_tool_error(
            _tool(client, "checkpoint_decide", {"checkpoint_id": cp["id"], "decision": "hold"}),
            "invalid_request",
        )

        # Approve after cancel is a no-op, not an error.
        cancelled = _ok(client, "run_update", {"run_slug": slug, "action": "cancel"})["run"]
        assert cancelled["status"] == "cancelled"
        late = _decide(client, cp["id"], "approve")
        assert late["applied"] is False
        run_id = cancelled["id"]
        assert _jobs(dsn, run_id) == 0
        detail = _ok(client, "run_get", {"run_slug": slug})
        assert detail["run"]["status"] == "cancelled"
        grill = [c for c in detail["checkpoints"] if c["id"] == cp["id"]]
        assert [c["status"] for c in grill] == ["superseded"]


# --- AC-15: byte caps fit the request and result limits -----------------------------------------


@pytest.mark.postgres
def test_interview_slot_byte_caps_fit_request_and_result_limits(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    dsn = migrated_db_urls["owner"]
    slug = "20261207-byte-caps"
    at_cap = "é" * 1333  # 7,998 JSON-escaped bytes
    over_cap = "é" * 1334  # 8,004: passes the character pre-filter, refused by the byte rule
    with TestClient(create_app(store), base_url=BASE_URL) as client:
        _register_project(client)
        started = _ok(client, "interview_start", _start_args(slug))
        run_id = started["run"]["id"]

        reply = _ok(
            client,
            "interview_answer",
            {"run_slug": slug, "answers": _answers([(s, at_cap) for s in SPEC_SLOTS])},
        )
        assert reply["missing_slots"] == []
        assert _interview_turns(dsn, run_id) == 1

        refused = _tool(
            client,
            "interview_answer",
            {"run_slug": slug, "answers": _answers([("scope", over_cap)])},
        )
        _assert_tool_error(refused, "invalid_request")
        assert _interview_turns(dsn, run_id) == 1

        finished = _tool(client, "interview_finish", {"run_slug": slug})
        assert finished.get("isError") is not True
        content = finished["structuredContent"]
        assert content["spec"]["content_text"].count(at_cap) == 5
        assert content["checkpoint"]["kind"] == "grill"

        detail = _ok(client, "run_get", {"run_slug": slug})
        assert {d["value"] for d in detail["decisions"]} == {at_cap}


# --- AC-8: cross-surface handoff ----------------------------------------------------------------


@pytest.mark.postgres
def test_interview_cross_surface_handoff(store: PostgresStore) -> None:
    with TestClient(create_app(store), base_url=BASE_URL) as client:
        _register_project(client)

        # Start over MCP, answer over REST, finish over MCP.
        slug = "20261207-handoff-mcp-first"
        _ok(client, "interview_start", _start_args(slug))
        rest_reply = client.post(
            f"/v1/interviews/{slug}/answers", json={"answers": _all_slots("-rest")}
        )
        assert rest_reply.status_code == 200
        assert rest_reply.json()["missing_slots"] == []
        finished = _ok(client, "interview_finish", {"run_slug": slug})
        assert finished["checkpoint"]["kind"] == "grill"

        expected = [{"key": s, "value": f"{s} answer-rest"} for s in SPEC_SLOTS]
        via_mcp = _ok(client, "run_get", {"run_slug": slug})["decisions"]
        via_rest = client.get(f"/v1/runs/{slug}").json()["decisions"]
        assert sorted(via_mcp, key=lambda d: d["key"]) == sorted(expected, key=lambda d: d["key"])
        assert via_rest == via_mcp

        # And the other way round: start over REST, answer over MCP, finish over REST.
        other = "20261207-handoff-rest-first"
        started = client.post("/v1/interviews", json=_start_args(other))
        assert started.status_code == 201
        mcp_reply = _ok(client, "interview_answer", {"run_slug": other, "answers": _all_slots()})
        assert set(mcp_reply) == set(rest_reply.json())  # same shape on both surfaces
        rest_finish = client.post(f"/v1/interviews/{other}/finish")
        assert rest_finish.status_code == 200
        assert set(rest_finish.json()) == set(finished)
        assert rest_finish.json()["checkpoint"]["kind"] == "grill"


# --- AC-9 surface half: bridge enrichment in a worker thread on both surfaces -------------------


@pytest.mark.postgres
def test_interview_start_external_context_via_surface(store: PostgresStore) -> None:
    working = create_app(store, external_context=McpExternalContextBridge(_stub_server()))
    with TestClient(working, base_url=BASE_URL) as client:
        _register_project(client)
        expected = {"configured": True, "text": STUB_TEXT, "truncated": False}

        via_mcp = _ok(client, "interview_start", _start_args("20261207-ctx-mcp"))
        assert via_mcp["external_context"] == expected

        # Fails red if the route is ever `async def`: the bridge degrades to text=null.
        via_rest = client.post("/v1/interviews", json=_start_args("20261207-ctx-rest"))
        assert via_rest.status_code == 201
        assert via_rest.json()["external_context"] == expected

    failing = create_app(
        store, external_context=McpExternalContextBridge(_stub_server(mode="raise"))
    )
    with TestClient(failing, base_url=BASE_URL) as client:
        degraded = {"configured": True, "text": None, "truncated": False}
        via_mcp = _ok(client, "interview_start", _start_args("20261207-ctx-fail-mcp"))
        assert via_mcp["external_context"] == degraded
        via_rest = client.post("/v1/interviews", json=_start_args("20261207-ctx-fail-rest"))
        assert via_rest.status_code == 201
        assert via_rest.json()["external_context"] == degraded
        for slug in ("20261207-ctx-fail-mcp", "20261207-ctx-fail-rest"):
            assert _ok(client, "run_get", {"run_slug": slug})["run"]["phase"] == "interview"
            assert client.get(f"/v1/runs/{slug}").status_code == 200


# --- DB-free surface wiring (runs without Postgres) ---------------------------------------------


def _run(slug: str, phase: str) -> Run:
    return Run(
        id=7,
        slug=slug,
        project_id=1,
        project_slug=PROJECT,
        campaign_id=None,
        title="Usage export",
        workflow="build-review-cold",
        status="awaiting_human" if phase == "interview" else "queued",
        phase=phase,
        runtime="claude",
        full_tilt=False,
        worktree_path=None,
        branch=None,
        base_sha=None,
        head_sha=None,
        issue_number=None,
        pr_number=None,
        created_at=NOW,
        updated_at=NOW,
        closed_at=None,
    )


class _FakeStore:
    """Answers the store calls the interview surfaces make; records decision writes.

    `phase` is what every looked-up run reports; `upsert_run_decisions` enforces it the way the
    real store does, raising `WrongPhaseError` outside the interview phase.
    """

    def __init__(self, *, phase: str = "interview") -> None:
        self.phase = phase
        self.upserts: list[dict[str, str]] = []

    def get_project_by_slug(self, slug: str) -> Project | None:
        return Project(
            id=1,
            slug=slug,
            github_repo=REPO,
            default_base_branch="main",
            allow_third_party_review=False,
            ci_covers_full_suite=False,
            gates=(),
            stack_tags=(),
            created_at=NOW,
        )

    def create_interview_run(self, *, slug: str, **kwargs: Any) -> Run:
        _ = kwargs
        return _run(slug, "interview")

    def get_run_by_slug(self, slug: str) -> Run | None:
        return _run(slug, self.phase)

    def list_run_decisions(self, run_id: int) -> list[RunDecision]:
        _ = run_id
        return []

    def upsert_run_decisions(
        self, run_id: int, *, decisions: dict[str, str], **kwargs: Any
    ) -> list[RunDecision]:
        _ = kwargs
        if self.phase != "interview":
            raise WrongPhaseError("run is not in the required phase")
        self.upserts.append(dict(decisions))
        return [
            RunDecision(id=i, run_id=run_id, decision_key=k, decision_value=v, created_at=NOW)
            for i, (k, v) in enumerate(decisions.items(), start=1)
        ]


def _fake_app(fake: _FakeStore, bridge: ExternalContextBridge | None = None) -> TestClient:
    # Safe: the tests drive only the Store methods `_FakeStore` implements; any other call
    # fails loudly with AttributeError (mapped to `internal`, which the asserts would catch).
    return TestClient(create_app(cast(Store, fake), external_context=bridge), base_url=BASE_URL)


def test_spec_slot_literal_and_answer_schema_match_the_rules() -> None:
    assert get_args(tools.SlotAnswerModel.model_fields["slot"].annotation) == SPEC_SLOTS
    schema = tools.TOOLS_BY_NAME["interview_answer"].tool.input_schema
    assert tuple(schema["properties"]["answers"]["items"]["properties"]["slot"]["enum"]) == (
        SPEC_SLOTS
    )
    names = [d.name for d in tools.TOOLS]
    assert names.index("project_upsert") < names.index("interview_start")
    assert names.index("interview_finish") < names.index("run_create")


def test_interview_start_bridge_text_on_both_surfaces_without_db() -> None:
    bridge = McpExternalContextBridge(_stub_server())
    expected = {"configured": True, "text": STUB_TEXT, "truncated": False}
    with _fake_app(_FakeStore(), bridge) as client:
        via_mcp = _ok(client, "interview_start", _start_args("20261207-fake-mcp"))
        assert via_mcp["external_context"] == expected
        assert via_mcp["missing_slots"] == list(SPEC_SLOTS)
        via_rest = client.post("/v1/interviews", json=_start_args("20261207-fake-rest"))
        assert via_rest.status_code == 201
        assert via_rest.json()["external_context"] == expected
        assert set(via_rest.json()) == set(via_mcp)


def test_interview_error_codes_map_to_fixed_strings_without_db() -> None:
    sentinel = "SENTINEL-caller-text-8830"
    slug = "20261207-fake-errors"
    with _fake_app(_FakeStore(phase="interview")) as client:
        incomplete = _tool(client, "interview_finish", {"run_slug": slug})
        _assert_tool_error(incomplete, "spec_incomplete")
        text = incomplete["content"][0]["text"]
        assert text == (
            "spec_incomplete: Every required spec slot needs an answer before the interview "
            "can finish."
        )
        resp = client.post(f"/v1/interviews/{slug}/finish")
        assert (resp.status_code, resp.json()) == (400, {"error": "spec_incomplete"})

    with _fake_app(_FakeStore(phase="queued")) as client:
        wrong = _tool(
            client,
            "interview_answer",
            {"run_slug": slug, "answers": _answers([("scope", sentinel)])},
        )
        _assert_tool_error(wrong, "wrong_phase")
        assert wrong["content"][0]["text"] == (
            "wrong_phase: The run is not at the interview step this action needs."
        )
        assert sentinel not in json.dumps(wrong)
        _assert_tool_error(_tool(client, "interview_finish", {"run_slug": slug}), "wrong_phase")
        resp = client.post(
            f"/v1/interviews/{slug}/answers", json={"answers": _answers([("scope", sentinel)])}
        )
        assert (resp.status_code, resp.json()) == (409, {"error": "wrong_phase"})
        resp = client.post(f"/v1/interviews/{slug}/finish")
        assert (resp.status_code, resp.json()) == (409, {"error": "wrong_phase"})


def test_over_cap_slot_is_refused_before_any_store_write_without_db() -> None:
    fake = _FakeStore()
    slug = "20261207-fake-caps"
    with _fake_app(fake) as client:
        at_cap = _ok(
            client,
            "interview_answer",
            {"run_slug": slug, "answers": _answers([(s, "é" * 1333) for s in SPEC_SLOTS])},
        )
        assert at_cap["missing_slots"] == []
        assert len(fake.upserts) == 1

        over = _tool(
            client,
            "interview_answer",
            {"run_slug": slug, "answers": _answers([("scope", "é" * 1334)])},
        )
        _assert_tool_error(over, "invalid_request")
        assert len(fake.upserts) == 1

        six = _tool(
            client,
            "interview_answer",
            {"run_slug": slug, "answers": [*_all_slots(), {"slot": "scope", "value": "x"}]},
        )
        _assert_tool_error(six, "invalid_request")
        unknown = _tool(
            client,
            "interview_answer",
            {"run_slug": slug, "answers": [{"slot": "budget", "value": "x"}]},
        )
        _assert_tool_error(unknown, "invalid_request")
        assert len(fake.upserts) == 1
