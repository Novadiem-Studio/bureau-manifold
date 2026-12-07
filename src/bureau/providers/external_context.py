"""Optional, warm-only external context bridge (FR-12, D-15, D-16, R-9, R-10).

Talks to an external MCP server (a Recallatron- or Current-style memory/work-tracking module)
for three warm calls: fetch project context at interview start, publish a promoted lesson, and
sync a work item's status.

Hard rules:
- Unconfigured by default: `McpExternalContextBridge.from_env` returns the null bridge when
  `BUREAU_EXTERNAL_CONTEXT_URL` is unset, and that is the only environment read for the bridge.
- Never blocks or fails intake: every failure, timeout, or `isError` reply degrades to
  `None` / `False`.
- Returned text is handed back to the caller and written nowhere (D-15).
- `bureau.worker.stager` never imports or receives this module, so external text cannot reach
  a cold review packet (R-10; pinned by `tests/test_layering.py` and
  `tests/worker/test_cold_stager.py`).

Threading: each sync method drives its own `anyio.run`, so the bridge only works from a thread
with no running event loop. Both callers are held to that: the MCP path calls it inside
`_dispatch_sync`, which runs in `anyio.to_thread`; the REST path calls it from a sync `def`
handler, which FastAPI runs in its threadpool. Called from inside a running loop, `anyio.run`
raises `RuntimeError`, which degrades to `None` / `False` like any other failure.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Protocol

import anyio
import mcp_types as types
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.server.lowlevel.server import Server

# shortcut: private SDK import, pinned mcp==2.3.0 has no public export; re-check on any mcp upgrade
from mcp.shared._httpx_utils import create_mcp_http_client

from bureau.exceptions import InvalidRequestError

ENV_URL = "BUREAU_EXTERNAL_CONTEXT_URL"
ENV_TOKEN = "BUREAU_EXTERNAL_CONTEXT_TOKEN"  # noqa: S105 - an env var name, not a secret

# What mcp 2.3.0 logs during a bridge call that can carry the remote's text (D-15):
# - "mcp.client.streamable_http": whole JSON-RPC messages at DEBUG ("SSE message: ..." for each
#   received SSE event, "Sending client message: ..." for each outgoing one) and parse-failure
#   tracebacks at ERROR.
# - "mcp.shared.jsonrpc_dispatcher": handler-failure tracebacks at ERROR.
# - "client" (mcp.client.session's module logger): callback-failure tracebacks at ERROR and a
#   notification-validation traceback at WARNING, whose pydantic error quotes the input.
# The bridge never uses the legacy SSE transport (mcp.client.sse), so that logger is not listed.
# The filter drops these records only while a bridge call is in flight in the current context;
# anyio child tasks inherit the flag, other threads and loops never see it, so unrelated MCP
# traffic logs as before. The bridge's own failure line goes to `_log`, which is not filtered.
# Re-check the logger names on any mcp upgrade.
_SDK_PAYLOAD_LOGGERS = ("mcp.client.streamable_http", "mcp.shared.jsonrpc_dispatcher", "client")
_in_bridge_call: ContextVar[bool] = ContextVar("bureau_external_context_call", default=False)
_log = logging.getLogger("bureau.providers.external_context")


class _BridgeCallLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        _ = record
        return not _in_bridge_call.get()


_BRIDGE_CALL_LOG_FILTER = _BridgeCallLogFilter()
for _name in _SDK_PAYLOAD_LOGGERS:
    logging.getLogger(_name).addFilter(_BRIDGE_CALL_LOG_FILTER)


@dataclass(frozen=True)
class ExternalContext:
    text: str
    truncated: bool


class ExternalContextBridge(Protocol):
    @property
    def configured(self) -> bool: ...

    def fetch_project_context(
        self,
        *,
        project_slug: str,
        github_repo: str,
        title: str,
        brief: str,
    ) -> ExternalContext | None: ...

    def publish_promoted_lesson(
        self,
        *,
        run_slug: str,
        failure_signature: str,
        artifact_patched: str,
    ) -> bool: ...

    def sync_work_item_status(
        self,
        *,
        run_slug: str,
        work_item_ref: str,
        status: str,
    ) -> bool: ...


class NullExternalContextBridge:
    """The default: no external module configured. Every call is a no-op."""

    @property
    def configured(self) -> bool:
        return False

    def fetch_project_context(
        self,
        *,
        project_slug: str,
        github_repo: str,
        title: str,
        brief: str,
    ) -> ExternalContext | None:
        _ = (project_slug, github_repo, title, brief)
        return None

    def publish_promoted_lesson(
        self,
        *,
        run_slug: str,
        failure_signature: str,
        artifact_patched: str,
    ) -> bool:
        _ = (run_slug, failure_signature, artifact_patched)
        return False

    def sync_work_item_status(
        self,
        *,
        run_slug: str,
        work_item_ref: str,
        status: str,
    ) -> bool:
        _ = (run_slug, work_item_ref, status)
        return False


def _joined_text(result: types.CallToolResult) -> str:
    return "\n".join(block.text for block in result.content if isinstance(block, types.TextContent))


class McpExternalContextBridge:
    """Bridge to an external MCP server, by URL or (in tests) an in-process low-level `Server`.

    The instance holds configuration only. `mcp.Client` refuses re-entry and
    `streamable_http_client` does not close a caller-supplied `http_client`, so every SDK object
    is built and closed inside one call.
    """

    def __init__(
        self,
        target: str | Server[Any],
        *,
        bearer_token: str | None = None,
        timeout_seconds: float = 5.0,
        max_context_chars: int = 8000,
        fetch_tool: str = "context_fetch",
        lesson_tool: str = "lesson_publish",
        work_item_tool: str = "work_item_sync",
    ) -> None:
        self._target = target
        self._bearer_token = bearer_token
        self._timeout_seconds = timeout_seconds
        self._max_context_chars = max_context_chars
        self._fetch_tool = fetch_tool
        self._lesson_tool = lesson_tool
        self._work_item_tool = work_item_tool

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> ExternalContextBridge:
        url = environ.get(ENV_URL, "").strip()
        if not url:
            return NullExternalContextBridge()
        if not url.startswith(("https://", "http://")):
            raise InvalidRequestError("external context URL must use http or https")
        token = environ.get(ENV_TOKEN, "").strip() or None
        return cls(url, bearer_token=token)

    @property
    def configured(self) -> bool:
        return True

    async def _call(self, tool: str, arguments: dict[str, Any]) -> types.CallToolResult:
        quiet = _in_bridge_call.set(True)
        try:
            return await self._call_quiet(tool, arguments)
        finally:
            _in_bridge_call.reset(quiet)

    async def _call_quiet(self, tool: str, arguments: dict[str, Any]) -> types.CallToolResult:
        with anyio.fail_after(self._timeout_seconds):
            target = self._target
            if isinstance(target, Server):
                async with Client(target) as client:
                    return await client.call_tool(tool, arguments)
            if self._bearer_token is not None:
                headers = {"Authorization": f"Bearer {self._bearer_token}"}
                async with (
                    create_mcp_http_client(headers=headers) as http_client,
                    Client(streamable_http_client(target, http_client=http_client)) as client,
                ):
                    return await client.call_tool(tool, arguments)
            async with Client(target) as client:
                return await client.call_tool(tool, arguments)

    def _call_sync(
        self, operation: str, tool: str, arguments: dict[str, Any]
    ) -> types.CallToolResult | None:
        # Catch `Exception`, not a narrower type: an HTTP 500 surfaces out of the SDK's task
        # group as an `ExceptionGroup`, a running loop gives `RuntimeError`, a timeout gives
        # `TimeoutError`. All of them must degrade, never fail intake. The one warning names the
        # operation (a fixed method name) and the exception's type only: never its message, the
        # URL, the token or the remote's text, any of which the message could carry.
        try:
            result = anyio.run(self._call, tool, arguments)
        except Exception as exc:
            _log.warning("external context %s failed: %s", operation, type(exc).__name__)
            return None
        if result.is_error:
            _log.warning("external context %s failed: remote returned is_error", operation)
            return None
        return result

    def fetch_project_context(
        self,
        *,
        project_slug: str,
        github_repo: str,
        title: str,
        brief: str,
    ) -> ExternalContext | None:
        result = self._call_sync(
            "fetch_project_context",
            self._fetch_tool,
            {
                "project_slug": project_slug,
                "github_repo": github_repo,
                "title": title,
                "brief": brief,
            },
        )
        if result is None:
            return None
        text = _joined_text(result)
        if len(text) > self._max_context_chars:
            return ExternalContext(text=text[: self._max_context_chars], truncated=True)
        return ExternalContext(text=text, truncated=False)

    def publish_promoted_lesson(
        self,
        *,
        run_slug: str,
        failure_signature: str,
        artifact_patched: str,
    ) -> bool:
        result = self._call_sync(
            "publish_promoted_lesson",
            self._lesson_tool,
            {
                "run_slug": run_slug,
                "failure_signature": failure_signature,
                "artifact_patched": artifact_patched,
            },
        )
        return result is not None

    def sync_work_item_status(
        self,
        *,
        run_slug: str,
        work_item_ref: str,
        status: str,
    ) -> bool:
        result = self._call_sync(
            "sync_work_item_status",
            self._work_item_tool,
            {"run_slug": run_slug, "work_item_ref": work_item_ref, "status": status},
        )
        return result is not None
