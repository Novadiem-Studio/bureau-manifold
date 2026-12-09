"""`/v1` validation failures answer a sanitized 422 (AC-12, issue #8).

The body is `{"error":"invalid_request","fields":[{"loc":[...],"msg":"..."}, ...]}`. Each field
entry holds exactly `loc` and `msg`: never the submitted value (`input`), pydantic's `ctx` or
its docs `url`, and an unknown key's own name is dropped from its `loc`. No database needed:
validation fails before any route body runs, and the stub store records any call it gets.
"""

from __future__ import annotations

from typing import Any, NoReturn, cast

import httpx2
from fastapi.testclient import TestClient

from bureau.api.app import create_app
from bureau.repositories.protocols import Store

BASE_URL = "https://api.thebureau.invalid"
BAD_SLUG = "NOT_A_SLUG_7f3a"
EXTRA_KEY = "zz_extra_7f3a"
BAD_WORKFLOW = "WORKFLOW_7f3a"
NESTED_EXTRA_KEY = "zz_nested_7f3a"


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


def test_published_422_schema_matches_the_sanitized_body() -> None:
    stub = _NoCallStore()
    resp = _client(stub).get("/openapi.json")
    assert resp.status_code == 200
    doc = resp.json()
    schemas = doc["components"]["schemas"]
    assert set(schemas["HTTPValidationError"]["properties"]) == {"error", "fields"}
    assert set(schemas["ValidationError"]["properties"]) == {"loc", "msg"}
    run_422 = doc["paths"]["/v1/runs"]["post"]["responses"]["422"]
    ref = run_422["content"]["application/json"]["schema"]["$ref"]
    assert ref == "#/components/schemas/HTTPValidationError"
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
