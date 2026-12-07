"""Warm-only ExternalContextBridge seam tests (D-15, D-16, R-9, AC-9 bridge half).

Every case runs against an in-process low-level `mcp` `Server` stub or an `httpx2.MockTransport`
behind a monkeypatched `create_mcp_http_client`. No socket, no real host.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable
from typing import Any

import anyio
import httpx2
import mcp_types as types
import pytest
from mcp.client import streamable_http
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel.server import Server

from bureau.exceptions import InvalidRequestError
from bureau.providers import external_context
from bureau.providers.external_context import (
    ExternalContext,
    McpExternalContextBridge,
    NullExternalContextBridge,
)

Context = ServerRequestContext[Any, Any]

TOKEN = "tok-canary-123"
URL = "https://context.thebureau.invalid"
TOOL_NAMES = ("context_fetch", "lesson_publish", "work_item_sync")

FETCH_ARGS: dict[str, str] = {
    "project_slug": "atlas-service",
    "github_repo": "acme-org/atlas-service",
    "title": "Add export",
    "brief": "Export ledgers as CSV.",
}


def _stub_server(
    *,
    text: str = "ctx from stub",
    mode: str = "ok",
    entered: threading.Event | None = None,
    release: threading.Event | None = None,
) -> Server[Any]:
    """Build a stub the way `bureau.api.mcp_server.server` builds its low-level server."""
    listing = types.ListToolsResult(
        tools=[types.Tool(name=name, input_schema={"type": "object"}) for name in TOOL_NAMES]
    )

    async def on_list_tools(
        ctx: Context, params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        _ = (ctx, params)
        return listing

    async def on_call_tool(
        ctx: Context, params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        _ = ctx
        if mode == "is_error":
            return types.CallToolResult(is_error=True, content=[types.TextContent(text=text)])
        if mode == "raise":
            raise RuntimeError("stub handler failure")
        if mode == "slow":
            await anyio.sleep(5)
        if mode == "hold":
            assert entered is not None and release is not None
            entered.set()
            while not release.is_set():
                await anyio.sleep(0.01)
        reply = text if params.name == "context_fetch" else "ok"
        return types.CallToolResult(content=[types.TextContent(text=reply)])

    return Server(
        "external-context-stub",
        version="0",
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )


def test_configured_fetch_returns_stub_text() -> None:
    bridge = McpExternalContextBridge(_stub_server(text="atlas uses ledgers"))
    assert bridge.configured is True
    got = bridge.fetch_project_context(**FETCH_ARGS)
    assert got == ExternalContext(text="atlas uses ledgers", truncated=False)


def test_fetch_truncates_long_reply_to_max_context_chars() -> None:
    bridge = McpExternalContextBridge(_stub_server(text="x" * 9000))
    got = bridge.fetch_project_context(**FETCH_ARGS)
    assert got is not None
    assert got.truncated is True
    assert len(got.text) == 8000


def test_fetch_is_error_reply_gives_none() -> None:
    bridge = McpExternalContextBridge(_stub_server(mode="is_error"))
    assert bridge.fetch_project_context(**FETCH_ARGS) is None


def test_fetch_raising_handler_gives_none() -> None:
    bridge = McpExternalContextBridge(_stub_server(mode="raise"))
    assert bridge.fetch_project_context(**FETCH_ARGS) is None


def test_fetch_slow_handler_times_out_to_none() -> None:
    bridge = McpExternalContextBridge(_stub_server(mode="slow"), timeout_seconds=0.2)
    started = time.monotonic()
    assert bridge.fetch_project_context(**FETCH_ARGS) is None
    assert time.monotonic() - started < 1.0


def test_publish_and_sync_return_true_on_success() -> None:
    bridge = McpExternalContextBridge(_stub_server())
    assert bridge.publish_promoted_lesson(
        run_slug="20261207-atlas-export",
        failure_signature="missing-null-guard",
        artifact_patched="agents/backend.md",
    )
    assert bridge.sync_work_item_status(
        run_slug="20261207-atlas-export", work_item_ref="ATLAS-12", status="in_review"
    )


@pytest.mark.parametrize("mode", ["is_error", "raise"])
def test_publish_and_sync_return_false_on_error(mode: str) -> None:
    bridge = McpExternalContextBridge(_stub_server(mode=mode))
    assert (
        bridge.publish_promoted_lesson(
            run_slug="20261207-atlas-export",
            failure_signature="missing-null-guard",
            artifact_patched="agents/backend.md",
        )
        is False
    )
    assert (
        bridge.sync_work_item_status(
            run_slug="20261207-atlas-export", work_item_ref="ATLAS-12", status="in_review"
        )
        is False
    )


def test_bridge_degrades_inside_a_running_event_loop() -> None:
    bridge = McpExternalContextBridge(_stub_server())

    async def main() -> ExternalContext | None:
        return bridge.fetch_project_context(**FETCH_ARGS)

    assert anyio.run(main) is None


def test_from_env_unset_returns_null_bridge() -> None:
    bridge = McpExternalContextBridge.from_env({})
    assert isinstance(bridge, NullExternalContextBridge)
    assert bridge.configured is False
    assert bridge.fetch_project_context(**FETCH_ARGS) is None
    assert (
        bridge.publish_promoted_lesson(run_slug="r", failure_signature="f", artifact_patched="a")
        is False
    )
    assert bridge.sync_work_item_status(run_slug="r", work_item_ref="w", status="s") is False


def test_from_env_rejects_non_http_url() -> None:
    with pytest.raises(InvalidRequestError):
        McpExternalContextBridge.from_env(
            {"BUREAU_EXTERNAL_CONTEXT_URL": "ftp://context.thebureau.invalid"}
        )


def test_from_env_with_url_returns_configured_bridge() -> None:
    bridge = McpExternalContextBridge.from_env(
        {"BUREAU_EXTERNAL_CONTEXT_URL": URL, "BUREAU_EXTERNAL_CONTEXT_TOKEN": TOKEN}
    )
    assert isinstance(bridge, McpExternalContextBridge)
    assert bridge.configured is True
    assert TOKEN not in repr(bridge)


def test_bridge_two_calls_on_one_instance() -> None:
    bridge = McpExternalContextBridge(_stub_server(text="same instance"))
    first = bridge.fetch_project_context(**FETCH_ARGS)
    second = bridge.fetch_project_context(**FETCH_ARGS)
    assert first == ExternalContext(text="same instance", truncated=False)
    assert second == first
    assert bridge.publish_promoted_lesson(
        run_slug="20261207-atlas-export",
        failure_signature="missing-null-guard",
        artifact_patched="agents/backend.md",
    )


class _RecordingFactory:
    """Stands in for `create_mcp_http_client` with its real signature, over a MockTransport."""

    def __init__(self, handler: Callable[[httpx2.Request], httpx2.Response]) -> None:
        self._handler = handler
        self.clients: list[httpx2.AsyncClient] = []
        self.auth_headers: list[str | None] = []

    def _record(self, request: httpx2.Request) -> httpx2.Response:
        self.auth_headers.append(request.headers.get("Authorization"))
        return self._handler(request)

    def __call__(
        self,
        headers: dict[str, str] | None = None,
        timeout: httpx2.Timeout | None = None,
        auth: httpx2.Auth | None = None,
    ) -> httpx2.AsyncClient:
        client = httpx2.AsyncClient(
            transport=httpx2.MockTransport(self._record),
            headers=headers,
            timeout=timeout,
            auth=auth,
        )
        self.clients.append(client)
        return client


def _fail_500(request: httpx2.Request) -> httpx2.Response:
    _ = request
    return httpx2.Response(500, text="boom")


def _json_rpc_stub(request: httpx2.Request) -> httpx2.Response:
    if request.method != "POST":
        return httpx2.Response(405)
    message: dict[str, Any] = json.loads(request.content)
    if "id" not in message:
        return httpx2.Response(202)
    method = message.get("method")
    result: dict[str, Any]
    if method == "initialize":
        result = {
            "protocolVersion": message["params"]["protocolVersion"],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "stub", "version": "0"},
        }
    elif method == "tools/list":
        result = {"tools": [{"name": "context_fetch", "inputSchema": {"type": "object"}}]}
    elif method == "tools/call":
        result = {"content": [{"type": "text", "text": "ctx-ok"}], "isError": False}
    else:
        result = {}
    return httpx2.Response(
        200,
        json={"jsonrpc": "2.0", "id": message["id"], "result": result},
        headers={"Content-Type": "application/json"},
    )


def _assert_token_not_logged(caplog: pytest.LogCaptureFixture) -> None:
    for record in caplog.records:
        assert TOKEN not in record.getMessage()
        assert TOKEN not in str(record.args)


def test_bridge_url_target_closes_its_http_client_on_failure(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    factory = _RecordingFactory(_fail_500)
    monkeypatch.setattr(external_context, "create_mcp_http_client", factory)
    bridge = McpExternalContextBridge(URL, bearer_token=TOKEN, timeout_seconds=1.0)

    assert bridge.fetch_project_context(**FETCH_ARGS) is None
    assert bridge.fetch_project_context(**FETCH_ARGS) is None

    assert len(factory.clients) == 2
    assert all(client.is_closed for client in factory.clients)
    assert f"Bearer {TOKEN}" in factory.auth_headers
    _assert_token_not_logged(caplog)


def test_bridge_url_target_closes_its_http_client_on_success(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    factory = _RecordingFactory(_json_rpc_stub)
    monkeypatch.setattr(external_context, "create_mcp_http_client", factory)
    bridge = McpExternalContextBridge(URL, bearer_token=TOKEN, timeout_seconds=1.0)

    expected = ExternalContext(text="ctx-ok", truncated=False)
    assert bridge.fetch_project_context(**FETCH_ARGS) == expected
    assert bridge.fetch_project_context(**FETCH_ARGS) == expected

    assert len(factory.clients) == 2
    assert all(client.is_closed for client in factory.clients)
    assert factory.auth_headers
    assert all(header == f"Bearer {TOKEN}" for header in factory.auth_headers)
    _assert_token_not_logged(caplog)


EXTERNAL_CANARY = "external-canary-7f3e"


def _sse_stub(request: httpx2.Request) -> httpx2.Response:
    """Answer `tools/call` as an SSE stream carrying the canary; the SDK debug-logs SSE payloads."""
    message: dict[str, Any] = json.loads(request.content) if request.method == "POST" else {}
    if message.get("method") != "tools/call":
        return _json_rpc_stub(request)
    reply = {
        "jsonrpc": "2.0",
        "id": message["id"],
        "result": {"content": [{"type": "text", "text": EXTERNAL_CANARY}], "isError": False},
    }
    return httpx2.Response(
        200,
        content=f"event: message\ndata: {json.dumps(reply)}\n\n".encode(),
        headers={"Content-Type": "text/event-stream"},
    )


@pytest.mark.parametrize("with_token", [True, False], ids=["bearer", "bare-url"])
def test_bridge_keeps_external_text_out_of_sdk_logs(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, with_token: bool
) -> None:
    caplog.set_level(logging.DEBUG)
    factory = _RecordingFactory(_sse_stub)
    if with_token:
        monkeypatch.setattr(external_context, "create_mcp_http_client", factory)
    else:
        monkeypatch.setattr(streamable_http, "create_mcp_http_client", factory)
    bridge = McpExternalContextBridge(
        URL, bearer_token=TOKEN if with_token else None, timeout_seconds=1.0
    )

    got = bridge.fetch_project_context(**FETCH_ARGS)

    assert got == ExternalContext(text=EXTERNAL_CANARY, truncated=False)
    assert factory.clients
    for record in caplog.records:
        assert EXTERNAL_CANARY not in record.getMessage()
        assert EXTERNAL_CANARY not in str(record.args)
    _assert_token_not_logged(caplog)


def test_sdk_logging_outside_a_bridge_call_is_untouched(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    logging.getLogger("mcp.client.streamable_http").debug("unrelated mcp call")
    assert "unrelated mcp call" in caplog.text


BRIDGE_LOGGER = "bureau.providers.external_context"


def _bridge_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.name == BRIDGE_LOGGER]


def _assert_nothing_sensitive_logged(caplog: pytest.LogCaptureFixture, *secrets: str) -> None:
    for record in caplog.records:
        rendered = f"{record.getMessage()} {record.args!r} {record.exc_text or ''}"
        for secret in secrets:
            assert secret not in rendered


def test_failed_call_logs_one_warning_with_the_exception_type_only(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(external_context, "create_mcp_http_client", _RecordingFactory(_fail_500))
    bridge = McpExternalContextBridge(URL, bearer_token=TOKEN, timeout_seconds=1.0)

    assert bridge.fetch_project_context(**FETCH_ARGS) is None

    records = _bridge_records(caplog)
    assert len(records) == 1
    assert records[0].levelno == logging.WARNING
    assert records[0].exc_info is None
    message = records[0].getMessage()
    assert re.fullmatch(r"external context fetch_project_context failed: [A-Za-z_]\w*", message)
    assert URL not in message
    _assert_nothing_sensitive_logged(caplog, TOKEN, "boom")


def test_timeout_logs_the_timeout_type_name(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    bridge = McpExternalContextBridge(_stub_server(mode="slow"), timeout_seconds=0.2)

    assert (
        bridge.sync_work_item_status(
            run_slug="20261207-atlas-export", work_item_ref="ATLAS-12", status="in_review"
        )
        is False
    )

    assert [record.getMessage() for record in _bridge_records(caplog)] == [
        "external context sync_work_item_status failed: TimeoutError"
    ]


def test_is_error_reply_logs_a_fixed_line_without_the_remote_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    bridge = McpExternalContextBridge(_stub_server(mode="is_error", text=EXTERNAL_CANARY))

    assert bridge.fetch_project_context(**FETCH_ARGS) is None

    assert [record.getMessage() for record in _bridge_records(caplog)] == [
        "external context fetch_project_context failed: remote returned is_error"
    ]
    _assert_nothing_sensitive_logged(caplog, EXTERNAL_CANARY)


def test_sdk_logging_on_another_thread_during_a_bridge_call_is_untouched(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    entered = threading.Event()
    release = threading.Event()
    bridge = McpExternalContextBridge(
        _stub_server(mode="hold", text="held reply", entered=entered, release=release),
        timeout_seconds=5.0,
    )
    results: list[ExternalContext | None] = []
    worker = threading.Thread(
        target=lambda: results.append(bridge.fetch_project_context(**FETCH_ARGS))
    )
    worker.start()
    try:
        assert entered.wait(timeout=5.0), "bridge call never reached the stub handler"
        logging.getLogger("mcp.client.streamable_http").debug("main thread mcp record")
    finally:
        release.set()
        worker.join(timeout=5.0)

    assert not worker.is_alive()
    assert results == [ExternalContext(text="held reply", truncated=False)]
    assert "main thread mcp record" in caplog.text
