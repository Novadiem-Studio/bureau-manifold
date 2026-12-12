"""`/v1` validation failures answer a sanitized 422 (AC-12, issue #8).

The body is `{"error":"invalid_request","fields":[{"loc":[...],"msg":"..."}, ...]}`. Each field
entry holds exactly `loc` and `msg`: never the submitted value (`input`), pydantic's `ctx` or
its docs `url`, and an unknown key's own name is dropped from its `loc`. No database needed:
validation fails before any route body runs, and the stub store records any call it gets.
Bodies FastAPI cannot parse at all (invalid UTF-8, nesting past the recursion limit) get the
same 422 instead of FastAPI's 400 `{"detail":...}`; the webhook route keeps its own 400.
"""

from __future__ import annotations

import json
from typing import Any, NoReturn, cast

import httpx2
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from bureau.api.app import ValidationErrorBody, create_app
from bureau.repositories.protocols import Store
from bureau.rules.webhooks import SIGNATURE_HEADER, sign_body

BASE_URL = "https://api.thebureau.invalid"
BAD_SLUG = "NOT_A_SLUG_7f3a"
BAD_ID = "NOT_AN_ID_7f3a"
EXTRA_KEY = "zz_extra_7f3a"
BAD_WORKFLOW = "WORKFLOW_7f3a"
NESTED_EXTRA_KEY = "zz_nested_7f3a"
WEBHOOK_SECRET = b"atlas-webhook-secret-0123456789-abcdef"
# Deep enough that the stdlib json parser raises RecursionError (it parses 5,000 levels on
# CPython 3.12 and fails at 10,000), and small enough (about 60 KB) to stay under the webhook
# route's 64 KiB body cap, so the webhook case reaches its parser, not the 413.
DEPTH = 30_000
INVALID_UTF8_BODY = b'{"slug": "' + BAD_SLUG.encode() + b'\xff\xfe"}'
TOO_DEEP_BODY = b'{"slug": "' + BAD_SLUG.encode() + b'", "x": ' + b"[" * DEPTH + b"]" * DEPTH + b"}"
UNPARSEABLE_BODIES = [
    pytest.param(INVALID_UTF8_BODY, id="invalid-utf8"),
    pytest.param(TOO_DEEP_BODY, id="too-deep"),
]
JSON_HEADERS = {"content-type": "application/json"}


class _NoCallStore:
    """Records the name of every store method a route reaches, then fails loudly."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name: str) -> NoReturn:
        self.calls.append(name)
        raise AssertionError(f"unexpected store call: {name}")


def _client(stub: _NoCallStore) -> TestClient:
    # Open mode (no AuthConfig): the 422 handler is what these requests reach.
    return TestClient(create_app(cast(Store, stub)), base_url=BASE_URL)


def _sanitized_fields(resp: httpx2.Response, *never_echoed: str) -> list[dict[str, Any]]:
    assert resp.status_code == 422
    assert resp.headers["content-type"] == "application/json"
    for value in never_echoed:
        assert value not in resp.text
    for key in ('"input"', '"ctx"', '"url"', '"detail"'):
        assert key not in resp.text
    body = resp.json()
    assert set(body) == {"error", "fields"}
    assert body["error"] == "invalid_request"
    fields = body["fields"]
    assert isinstance(fields, list) and fields
    for entry in fields:
        assert set(entry) == {"loc", "msg"}
        assert isinstance(entry["msg"], str) and entry["msg"]
        assert isinstance(entry["loc"], list)
        for part in entry["loc"]:
            assert type(part) in (str, int)
    # The model that publishes the schema accepts every body the handlers send.
    ValidationErrorBody.model_validate(body)
    return cast(list[dict[str, Any]], fields)


def _locs(fields: list[dict[str, Any]]) -> list[list[str | int]]:
    return sorted((entry["loc"] for entry in fields), key=repr)


def test_bad_value_extra_key_and_missing_field_are_sanitized() -> None:
    stub = _NoCallStore()
    resp = _client(stub).post(
        "/v1/runs",
        json={
            "slug": BAD_SLUG,
            "project_slug": "atlas-service",
            "workflow": BAD_WORKFLOW,
            EXTRA_KEY: 1,
        },
    )
    fields = _sanitized_fields(resp, BAD_SLUG, EXTRA_KEY, BAD_WORKFLOW)
    # The extra key's own name is dropped: its loc is just the body it sits in.
    assert _locs(fields) == _locs(
        [
            {"loc": ["body", "slug"]},
            {"loc": ["body", "title"]},
            {"loc": ["body", "workflow"]},
            {"loc": ["body"]},
        ]
    )
    assert stub.calls == []


def test_nested_extra_key_keeps_its_parent_loc_but_not_its_name() -> None:
    stub = _NoCallStore()
    resp = _client(stub).post(
        "/v1/projects",
        json={
            "slug": "atlas-service",
            "github_repo": "acme-org/atlas-service",
            "gates": [{"name": "tests", "command": "make test", NESTED_EXTRA_KEY: True}],
        },
    )
    fields = _sanitized_fields(resp, NESTED_EXTRA_KEY)
    assert [entry["loc"] for entry in fields] == [["body", "gates", 0]]
    assert stub.calls == []


def test_malformed_json_body_is_sanitized() -> None:
    stub = _NoCallStore()
    resp = _client(stub).post(
        "/v1/runs",
        content=b'{"slug": "' + BAD_SLUG.encode() + b'", "title": ',
        headers={"content-type": "application/json"},
    )
    fields = _sanitized_fields(resp, BAD_SLUG)
    assert len(fields) == 1
    assert fields[0]["loc"][0] == "body"
    assert stub.calls == []


def test_bad_query_parameter_is_sanitized() -> None:
    stub = _NoCallStore()
    resp = _client(stub).get("/v1/runs", params={"limit": "0"})
    fields = _sanitized_fields(resp)
    assert [entry["loc"] for entry in fields] == [["query", "limit"]]
    assert stub.calls == []


def test_bad_path_parameter_is_sanitized() -> None:
    stub = _NoCallStore()
    resp = _client(stub).post(f"/v1/checkpoints/{BAD_ID}/decide", json={"decision": "approve"})
    fields = _sanitized_fields(resp, BAD_ID)
    assert [entry["loc"] for entry in fields] == [["path", "checkpoint_id"]]
    assert stub.calls == []


@pytest.mark.parametrize("body", UNPARSEABLE_BODIES)
def test_unparseable_body_is_the_sanitized_422_not_fastapis_400(body: bytes) -> None:
    stub = _NoCallStore()
    resp = _client(stub).post("/v1/runs", content=body, headers=JSON_HEADERS)
    fields = _sanitized_fields(resp, BAD_SLUG)
    assert [entry["loc"] for entry in fields] == [["body"]]
    assert stub.calls == []


def test_other_http_exceptions_keep_fastapis_default_body() -> None:
    app = create_app(cast(Store, _NoCallStore()))

    @app.get("/v1/test-only/teapot")
    def teapot() -> None:
        raise HTTPException(status_code=400, detail="a different 400")

    client = TestClient(app, base_url=BASE_URL)
    resp = client.get("/v1/test-only/teapot")
    assert (resp.status_code, resp.json()) == (400, {"detail": "a different 400"})
    missing = client.get("/v1/no-such-route")
    assert (missing.status_code, missing.json()) == (404, {"detail": "Not Found"})


@pytest.mark.parametrize("body", UNPARSEABLE_BODIES)
def test_webhook_route_keeps_its_own_400_for_unparseable_bodies(body: bytes) -> None:
    stub = _NoCallStore()
    app = create_app(cast(Store, stub), webhook_secret=WEBHOOK_SECRET)
    resp = TestClient(app, base_url=BASE_URL).post(
        "/v1/webhooks/inbound",
        content=body,
        headers={**JSON_HEADERS, SIGNATURE_HEADER: sign_body(WEBHOOK_SECRET, "inbound", body)},
    )
    assert (resp.status_code, resp.content) == (400, b'{"error":"invalid_request"}')
    assert stub.calls == []


def _refs(node: Any) -> list[str]:
    if isinstance(node, dict):
        own = [node["$ref"]] if isinstance(node.get("$ref"), str) else []
        return own + [ref for value in node.values() for ref in _refs(value)]
    if isinstance(node, list):
        return [ref for value in node for ref in _refs(value)]
    return []


def test_published_422_schema_is_the_models_schema() -> None:
    stub = _NoCallStore()
    resp = _client(stub).get("/openapi.json")
    assert resp.status_code == 200
    doc = resp.json()
    schemas = doc["components"]["schemas"]

    expected = ValidationErrorBody.model_json_schema(
        ref_template="#/components/schemas/{model}", mode="serialization"
    )
    expected_defs = expected.pop("$defs")
    assert schemas["HTTPValidationError"] == json.loads(json.dumps(expected))
    for name, sub_schema in expected_defs.items():
        assert schemas[name] == json.loads(json.dumps(sub_schema))
    # FastAPI's default entry (with `input` and `ctx`) is gone, not left dangling.
    assert "ValidationError" not in schemas

    envelope = schemas["HTTPValidationError"]
    assert envelope["required"] == ["error", "fields"]
    assert envelope["properties"]["error"]["const"] == "invalid_request"
    field_ref = envelope["properties"]["fields"]["items"]["$ref"]
    field = schemas[field_ref.rsplit("/", 1)[1]]
    assert field["required"] == ["loc", "msg"]
    assert field["additionalProperties"] is False
    assert field["properties"]["loc"]["items"] == {
        "anyOf": [{"type": "string"}, {"type": "integer"}]
    }
    assert field["properties"]["msg"]["type"] == "string"

    run_422 = doc["paths"]["/v1/runs"]["post"]["responses"]["422"]
    ref = run_422["content"]["application/json"]["schema"]["$ref"]
    assert ref == "#/components/schemas/HTTPValidationError"
    # Every reference in the document still resolves to a published component.
    for any_ref in _refs(doc):
        assert any_ref.startswith("#/components/schemas/")
        assert any_ref.rsplit("/", 1)[1] in schemas
    assert stub.calls == []


def test_open_mode_non_json_probe_upsert_gets_the_sanitized_body() -> None:
    # FastAPI decodes a JSON body before the open-mode 403 dependency runs (prompt 05), so
    # non-JSON reaches the 422 handler; this pins that it is the sanitized one.
    stub = _NoCallStore()
    resp = _client(stub).post(
        "/v1/ops/probes",
        content=b"{not json",
        headers={"content-type": "application/json"},
    )
    fields = _sanitized_fields(resp, "not json")
    assert len(fields) == 1
    assert fields[0]["loc"][0] == "body"
    assert stub.calls == []
