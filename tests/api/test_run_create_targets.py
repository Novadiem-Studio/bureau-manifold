"""`run_create` review targets and the `code-review` `shift_workflow` guard (run-local AC-12, D-8).

Over the bare-root MCP endpoint and `/v1`, on Postgres 17:
- `code-review` takes exactly one of `target_branch` / `target_pr_number`; every other workflow
  refuses both; a branch outside `^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$` or holding `..` is
  refused. These rule refusals come from the service: MCP `invalid_request`, REST 400.
- Field-shape failures (`max_length=200`, `ge=1`, wrong type, a target on `/v1/interviews`) are
  REST 422 through the sanitized handler.
- No refusal echoes the submitted value, and none writes a run.
- A valid request stores the branch in `runs.branch` or the number in `runs.pr_number`.
- `interview_start` / `InterviewStartBody` keep today's fields.
- `run_update(shift_workflow)` into or out of `code-review` is refused with no command row.
"""

from __future__ import annotations

import json
from typing import Any

import httpx2
import psycopg
import pytest
from fastapi.testclient import TestClient

from bureau.api.app import create_app
from bureau.repositories.postgres import PostgresStore

pytestmark = pytest.mark.postgres

BASE_URL = "https://mcp.thebureau.invalid"
PROJECT = "atlas-service"
REPO = "acme-org/atlas-service"
MCP_HEADERS = {
    "accept": "application/json, text/event-stream",
    "content-type": "application/json",
}
SENTINEL = "zzsentinel7f3a"
SENTINEL_PR = 987_654_321
NEW_RUN_FIELDS = {
    "slug",
    "project_slug",
    "title",
    "workflow",
    "runtime",
    "full_tilt",
    "issue_number",
    "initial_prompt",
}
TARGET_FIELDS = {"target_branch", "target_pr_number"}
SURFACES = ["mcp", "rest"]


# --- helpers ---------------------------------------------------------------------------------


def _mcp_call(client: TestClient, method: str, params: dict[str, Any]) -> dict[str, Any]:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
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


def _assert_mcp_refused(result: dict[str, Any], *never_echoed: str) -> None:
    assert result["isError"] is True
    assert result["structuredContent"] == {"error": "invalid_request"}
    text = json.dumps(result)
    for value in never_echoed:
        assert value not in text


def _assert_rest_400(resp: httpx2.Response, *never_echoed: str) -> None:
    assert resp.status_code == 400, resp.text
    assert resp.json() == {"error": "invalid_request"}
    for value in never_echoed:
        assert value not in resp.text


def _assert_rest_422(resp: httpx2.Response, *never_echoed: str) -> list[Any]:
    """The sanitized 422 shape `tests/api/test_validation_errors.py` pins: `loc` and `msg` only."""
    assert resp.status_code == 422, resp.text
    for value in never_echoed:
        assert value not in resp.text
    for key in ('"input"', '"ctx"', '"url"', '"detail"'):
        assert key not in resp.text
    body = resp.json()
    assert set(body) == {"error", "fields"}
    assert body["error"] == "invalid_request"
    assert body["fields"]
    for entry in body["fields"]:
        assert set(entry) == {"loc", "msg"}
    return [entry["loc"] for entry in body["fields"]]


def _count(dsn: str, sql: str, params: tuple[object, ...]) -> int:
    with psycopg.connect(dsn) as conn:
        row = conn.execute(sql, params).fetchone()
    assert row is not None
    return int(row[0])


def _runs_with_slug(dsn: str, slug: str) -> int:
    return _count(dsn, "select count(*) from bureau.runs where slug = %s", (slug,))


def _shift_commands(dsn: str, run_id: int) -> int:
    return _count(
        dsn,
        "select count(*) from bureau.commands where run_id = %s and kind = 'shift_workflow'",
        (run_id,),
    )


def _run_target(dsn: str, run_id: int) -> tuple[str | None, int | None]:
    with psycopg.connect(dsn) as conn:
        row = conn.execute(
            "select branch, pr_number from bureau.runs where id = %s", (run_id,)
        ).fetchone()
    assert row is not None
    return row[0], row[1]


def _register_project(client: TestClient) -> None:
    _ok(client, "project_upsert", {"slug": PROJECT, "github_repo": REPO})


def _new_run(slug: str, workflow: str, **targets: Any) -> dict[str, Any]:
    return {
        "slug": slug,
        "project_slug": PROJECT,
        "title": "Review the ledger change",
        "workflow": workflow,
        **targets,
    }


def _create(client: TestClient, surface: str, body: dict[str, Any]) -> dict[str, Any]:
    if surface == "mcp":
        created: dict[str, Any] = _ok(client, "run_create", body)["run"]
        return created
    resp = client.post("/v1/runs", json=body)
    assert resp.status_code == 201, resp.text
    run: dict[str, Any] = resp.json()["run"]
    return run


# --- rule refusals: MCP invalid_request, REST 400, nothing echoed, no run written ----------------

RULE_REFUSALS = [
    pytest.param("code-review", {}, (), id="code-review-neither"),
    pytest.param(
        "code-review",
        {"target_branch": f"feat/{SENTINEL}", "target_pr_number": SENTINEL_PR},
        (SENTINEL, str(SENTINEL_PR)),
        id="code-review-both",
    ),
    pytest.param(
        "code-review",
        {"target_branch": f"feat/a..{SENTINEL}"},
        (SENTINEL,),
        id="branch-dot-dot",
    ),
    pytest.param(
        "code-review", {"target_branch": f"-{SENTINEL}"}, (SENTINEL,), id="branch-leading-dash"
    ),
    pytest.param(
        "code-review", {"target_branch": f"feat {SENTINEL}"}, (SENTINEL,), id="branch-space"
    ),
    pytest.param(
        "code-review", {"target_branch": f"{SENTINEL}\n"}, (SENTINEL,), id="branch-newline"
    ),
    pytest.param("code-review", {"target_branch": ""}, (), id="branch-empty"),
    pytest.param(
        "build-review-cold",
        {"target_branch": f"feat/{SENTINEL}"},
        (SENTINEL,),
        id="other-workflow-branch",
    ),
    pytest.param(
        "bureau-lite",
        {"target_pr_number": SENTINEL_PR},
        (str(SENTINEL_PR),),
        id="other-workflow-pr",
    ),
    pytest.param("feature", {"target_branch": ""}, (), id="other-workflow-empty-branch"),
]


@pytest.mark.parametrize("surface", SURFACES)
@pytest.mark.parametrize(("workflow", "targets", "never_echoed"), RULE_REFUSALS)
def test_rule_refusals_are_fixed_and_write_no_run(
    store: PostgresStore,
    migrated_db_urls: dict[str, str],
    surface: str,
    workflow: str,
    targets: dict[str, Any],
    never_echoed: tuple[str, ...],
) -> None:
    dsn = migrated_db_urls["owner"]
    slug = "20261229-target-refused"
    body = _new_run(slug, workflow, **targets)
    with TestClient(create_app(store), base_url=BASE_URL) as client:
        _register_project(client)
        if surface == "mcp":
            _assert_mcp_refused(_tool(client, "run_create", body), *never_echoed)
        else:
            _assert_rest_400(client.post("/v1/runs", json=body), *never_echoed)
    assert _runs_with_slug(dsn, slug) == 0


# --- shape refusals: REST 422 through the sanitized handler (MCP: invalid_request) ---------------

SHAPE_REFUSALS = [
    pytest.param({"target_branch": "a" * 200 + SENTINEL}, "target_branch", id="branch-too-long"),
    pytest.param({"target_pr_number": 0}, "target_pr_number", id="pr-zero"),
    pytest.param({"target_pr_number": -SENTINEL_PR}, "target_pr_number", id="pr-negative"),
    pytest.param({"target_pr_number": SENTINEL}, "target_pr_number", id="pr-wrong-type"),
    # Strict, as MCP is: lax mode would coerce each of these to a PR number.
    pytest.param({"target_pr_number": True}, "target_pr_number", id="pr-bool"),
    pytest.param({"target_pr_number": str(SENTINEL_PR)}, "target_pr_number", id="pr-numeric-str"),
    pytest.param({"target_pr_number": float(SENTINEL_PR)}, "target_pr_number", id="pr-whole-float"),
    pytest.param({"target_branch": SENTINEL_PR}, "target_branch", id="branch-wrong-type"),
]


@pytest.mark.parametrize(("targets", "field"), SHAPE_REFUSALS)
def test_shape_refusals_are_sanitized_422_and_mcp_invalid_request(
    store: PostgresStore,
    migrated_db_urls: dict[str, str],
    targets: dict[str, Any],
    field: str,
) -> None:
    dsn = migrated_db_urls["owner"]
    slug = "20261229-target-shape"
    body = _new_run(slug, "code-review", **targets)
    echoed = (SENTINEL, str(SENTINEL_PR))
    with TestClient(create_app(store), base_url=BASE_URL) as client:
        _register_project(client)
        locs = _assert_rest_422(client.post("/v1/runs", json=body), *echoed)
        assert ["body", field] in locs
        _assert_mcp_refused(_tool(client, "run_create", body), *echoed)
    assert _runs_with_slug(dsn, slug) == 0


# --- valid targets are stored ------------------------------------------------------------------


@pytest.mark.parametrize("surface", SURFACES)
def test_branch_target_is_stored_in_runs_branch(
    store: PostgresStore, migrated_db_urls: dict[str, str], surface: str
) -> None:
    dsn = migrated_db_urls["owner"]
    branch = "feat/atlas-ledger_v2.1"
    with TestClient(create_app(store), base_url=BASE_URL) as client:
        _register_project(client)
        run = _create(
            client,
            surface,
            _new_run("20261229-review-branch", "code-review", target_branch=branch),
        )
    assert (run["workflow"], run["branch"], run["pr_number"]) == ("code-review", branch, None)
    assert _run_target(dsn, run["id"]) == (branch, None)


@pytest.mark.parametrize("surface", SURFACES)
def test_pr_target_is_stored_in_runs_pr_number(
    store: PostgresStore, migrated_db_urls: dict[str, str], surface: str
) -> None:
    dsn = migrated_db_urls["owner"]
    with TestClient(create_app(store), base_url=BASE_URL) as client:
        _register_project(client)
        run = _create(
            client, surface, _new_run("20261229-review-pr", "code-review", target_pr_number=42)
        )
    assert (run["branch"], run["pr_number"]) == (None, 42)
    assert _run_target(dsn, run["id"]) == (None, 42)


def test_longest_valid_branch_is_accepted(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    dsn = migrated_db_urls["owner"]
    branch = "a" * 200
    with TestClient(create_app(store), base_url=BASE_URL) as client:
        _register_project(client)
        run = _create(
            client, "rest", _new_run("20261229-review-long", "code-review", target_branch=branch)
        )
    assert _run_target(dsn, run["id"]) == (branch, None)


# --- interview_start keeps today's fields ------------------------------------------------------


def test_interview_start_schemas_are_unchanged(store: PostgresStore) -> None:
    with TestClient(create_app(store), base_url=BASE_URL) as client:
        listed = _mcp_call(client, "tools/list", {})["result"]["tools"]
        openapi = client.get("/openapi.json").json()
    schemas = {tool["name"]: tool["inputSchema"] for tool in listed}
    assert set(schemas["interview_start"]["properties"]) == NEW_RUN_FIELDS
    assert set(schemas["run_create"]["properties"]) == NEW_RUN_FIELDS | TARGET_FIELDS
    assert schemas["run_create"]["properties"]["target_branch"]["maxLength"] == 200
    assert schemas["run_create"]["properties"]["target_pr_number"]["minimum"] == 1
    components = openapi["components"]["schemas"]
    assert set(components["InterviewStartBody"]["properties"]) == NEW_RUN_FIELDS
    assert set(components["RunCreateBody"]["properties"]) == NEW_RUN_FIELDS | TARGET_FIELDS


@pytest.mark.parametrize("field", sorted(TARGET_FIELDS))
def test_interview_start_refuses_a_target_field(
    store: PostgresStore, migrated_db_urls: dict[str, str], field: str
) -> None:
    dsn = migrated_db_urls["owner"]
    slug = "20261229-interview-target"
    value: Any = f"feat/{SENTINEL}" if field == "target_branch" else SENTINEL_PR
    body = _new_run(slug, "code-review", **{field: value})
    echoed = (SENTINEL, str(SENTINEL_PR), field)
    with TestClient(create_app(store), base_url=BASE_URL) as client:
        _register_project(client)
        locs = _assert_rest_422(client.post("/v1/interviews", json=body), *echoed)
        # The unknown key's own name is dropped from its loc.
        assert locs == [["body"]]
        _assert_mcp_refused(_tool(client, "interview_start", body), *echoed)
    assert _runs_with_slug(dsn, slug) == 0


# --- shift_workflow into and out of code-review ------------------------------------------------


SHIFT_REFUSALS = [
    pytest.param("build-review-cold", {}, "code-review", id="into-code-review"),
    pytest.param("code-review", {"target_branch": "feat/x"}, "feature", id="out-of-code-review"),
    pytest.param("code-review", {"target_pr_number": 3}, "code-review", id="code-review-to-self"),
    pytest.param("code-review", {"target_branch": "feat/x"}, " bug-fix ", id="padded-value"),
]


@pytest.mark.parametrize("surface", SURFACES)
@pytest.mark.parametrize(("workflow", "targets", "value"), SHIFT_REFUSALS)
def test_shift_workflow_touching_code_review_is_refused(
    store: PostgresStore,
    migrated_db_urls: dict[str, str],
    surface: str,
    workflow: str,
    targets: dict[str, Any],
    value: str,
) -> None:
    dsn = migrated_db_urls["owner"]
    with TestClient(create_app(store), base_url=BASE_URL) as client:
        _register_project(client)
        run = _create(client, "rest", _new_run("20261229-shift-refused", workflow, **targets))
        if surface == "mcp":
            result = _tool(
                client,
                "run_update",
                {"run_slug": run["slug"], "action": "shift_workflow", "value": value},
            )
            _assert_mcp_refused(result)
        else:
            resp = client.post(
                f"/v1/runs/{run['slug']}/actions",
                json={"action": "shift_workflow", "value": value},
            )
            _assert_rest_400(resp)
    assert _shift_commands(dsn, run["id"]) == 0
    stored = store.get_run_by_id(run["id"])
    assert stored is not None and stored.workflow == workflow


@pytest.mark.parametrize("surface", SURFACES)
def test_shift_between_build_workflows_still_appends_its_command(
    store: PostgresStore, migrated_db_urls: dict[str, str], surface: str
) -> None:
    """The positive control: the guard refuses only shifts that touch code-review."""
    dsn = migrated_db_urls["owner"]
    with TestClient(create_app(store), base_url=BASE_URL) as client:
        _register_project(client)
        run = _create(client, "rest", _new_run("20261229-shift-ok", "build-review-cold"))
        if surface == "mcp":
            _ok(
                client,
                "run_update",
                {"run_slug": run["slug"], "action": "shift_workflow", "value": "feature"},
            )
        else:
            resp = client.post(
                f"/v1/runs/{run['slug']}/actions",
                json={"action": "shift_workflow", "value": "feature"},
            )
            assert resp.status_code == 200, resp.text
    assert _shift_commands(dsn, run["id"]) == 1


@pytest.mark.parametrize("surface", SURFACES)
def test_other_actions_on_a_code_review_run_are_not_refused(
    store: PostgresStore, migrated_db_urls: dict[str, str], surface: str
) -> None:
    dsn = migrated_db_urls["owner"]
    with TestClient(create_app(store), base_url=BASE_URL) as client:
        _register_project(client)
        run = _create(
            client,
            "rest",
            _new_run("20261229-review-pause", "code-review", target_branch="feat/x"),
        )
        if surface == "mcp":
            _ok(client, "run_update", {"run_slug": run["slug"], "action": "pause"})
        else:
            resp = client.post(f"/v1/runs/{run['slug']}/actions", json={"action": "pause"})
            assert resp.status_code == 200, resp.text
    assert (
        _count(
            dsn,
            "select count(*) from bureau.commands where run_id = %s and kind = 'pause'",
            (run["id"],),
        )
        == 1
    )
