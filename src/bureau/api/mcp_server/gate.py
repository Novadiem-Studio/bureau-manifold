"""Pure ASGI gate in front of `McpSurface`, mounted at bare root `/` and `/mcp` (AC-3).

Enforces:
- `POST` only (`405` + `Allow: POST` on `GET` or any other method).
- `Origin` header absent or matching request `Host` (`403` otherwise).
- Request body <= 64 KiB (`413` otherwise).
- Single JSON-RPC object (`subscriptions/listen` and batches refused with `400`).
- Error envelopes normalized to fixed bodies so SDK parse/validation internals never leak.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlsplit

from mcp_types.jsonrpc import (
    INTERNAL_ERROR,
    INVALID_REQUEST,
    PARSE_ERROR,
    UNSUPPORTED_PROTOCOL_VERSION,
)
from mcp_types.version import MODERN_PROTOCOL_VERSIONS
from starlette.requests import Request
from starlette.routing import Match, Route

from bureau.api.mcp_server.server import (
    REQUEST_MAX_BYTES,
    RESULT_MAX_BYTES,
    McpSurface,
    Message,
    Receive,
    Scope,
    Send,
)

LISTEN_METHOD = "subscriptions/listen"
RequestId = str | int | None
INTERNAL_CODES = frozenset({0, INTERNAL_ERROR})
# CallToolResult carries both escaped TextContent and structuredContent plus JSON-RPC envelope.
WIRE_RESPONSE_MAX_BYTES = RESULT_MAX_BYTES * 3 + 8192


def _normalise_host(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = raw.strip().lower()
    if not cleaned:
        return None
    return cleaned


def _origin_allowed(origins: list[str], host: str | None) -> bool:
    if not origins:
        return True
    if len(origins) != 1 or host is None:
        return False
    value = origins[0]
    if any(c.isspace() or c in ",@\\" for c in value):
        return False
    try:
        parts = urlsplit(value)
        _ = parts.port
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return False
    if parts.path or parts.query or parts.fragment or value.endswith(("?", "#")):
        return False
    return _normalise_host(parts.netloc) == host


def _own_id(value: object) -> RequestId:
    if isinstance(value, str) or (isinstance(value, int) and not isinstance(value, bool)):
        return value
    return None


def _fixed_body(request_id: RequestId, code: int, status: int) -> bytes:
    internal = status >= 500 or code in INTERNAL_CODES
    error: dict[str, Any] = {
        "code": code,
        "message": "internal" if internal else "invalid_request",
    }
    if code == UNSUPPORTED_PROTOCOL_VERSION:
        error["data"] = {"supported": list(MODERN_PROTOCOL_VERSIONS), "requested": ""}
    body = {"jsonrpc": "2.0", "id": request_id, "error": error}
    return json.dumps(body, separators=(",", ":")).encode("utf-8")


async def _send(
    send: Send, status: int, body: bytes, extra_headers: Sequence[tuple[bytes, bytes]] = ()
) -> None:
    headers = [(b"content-length", str(len(body)).encode("ascii")), *extra_headers]
    if body:
        headers.append((b"content-type", b"application/json"))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body, "more_body": False})


async def _refuse(
    send: Send,
    status: int,
    code: int = INVALID_REQUEST,
    request_id: RequestId = None,
    extra_headers: Sequence[tuple[bytes, bytes]] = (),
) -> None:
    await _send(send, status, _fixed_body(request_id, code, status), extra_headers)


class _Buffered:
    def __init__(self) -> None:
        self.status: int | None = None
        self.body = bytearray()
        self.too_large = False
        self.complete = False

    async def send(self, message: Message) -> None:
        if message["type"] == "http.response.start":
            self.status = int(message["status"])
        elif message["type"] == "http.response.body":
            chunk = bytes(message.get("body", b""))
            if len(self.body) + len(chunk) > WIRE_RESPONSE_MAX_BYTES:
                self.too_large = True
            elif not self.too_large:
                self.body.extend(chunk)
            if not message.get("more_body", False):
                self.complete = True


class McpGate:
    def __init__(self, surface: McpSurface) -> None:
        self.surface = surface

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return

        if scope["method"] != "POST":
            await _refuse(send, 405, extra_headers=[(b"allow", b"POST")])
            return

        request = Request(scope)
        host = _normalise_host(request.headers.get("host"))
        if not _origin_allowed(request.headers.getlist("origin"), host):
            await _refuse(send, 403)
            return

        body = bytearray()
        while True:
            message = await receive()
            if message["type"] != "http.request":
                return
            body.extend(message.get("body", b""))
            if len(body) > REQUEST_MAX_BYTES:
                await _refuse(send, 413)
                return
            if not message.get("more_body", False):
                break

        try:
            decoded = json.loads(body)
        except (ValueError, RecursionError):
            await _refuse(send, 400, PARSE_ERROR)
            return

        if not isinstance(decoded, dict):
            await _refuse(send, 400, INVALID_REQUEST)
            return

        request_id = _own_id(decoded.get("id"))
        method = decoded.get("method")
        if isinstance(method, str):
            if method == LISTEN_METHOD:
                await _refuse(send, 400, INVALID_REQUEST, request_id)
                return
        elif not ("id" in decoded and "result" in decoded):
            await _refuse(send, 400, INVALID_REQUEST, request_id)
            return

        replayed = False

        async def replay() -> Message:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        buffered = _Buffered()
        try:
            await self.surface.handle_request(scope, replay, buffered.send)
        except Exception:
            await _refuse(send, 500, INTERNAL_ERROR, request_id)
            return

        status = buffered.status
        if status is None or not buffered.complete or buffered.too_large:
            await _refuse(send, 500, INTERNAL_ERROR, request_id)
            return
        if status == 202:
            await _send(send, 202, b"")
            return
        try:
            out_decoded: object = json.loads(buffered.body)
        except (ValueError, RecursionError):
            out_decoded = None
        err = out_decoded.get("error") if isinstance(out_decoded, dict) else None
        if status >= 400 or err is not None:
            code = err.get("code") if isinstance(err, dict) else None
            if not isinstance(code, int) or isinstance(code, bool):
                code = INTERNAL_ERROR if status >= 500 else INVALID_REQUEST
            await _refuse(send, status, code, request_id)
            return
        if not 200 <= status < 300 or not isinstance(out_decoded, dict):
            await _refuse(send, 500, INTERNAL_ERROR, request_id)
            return
        await _send(send, status, bytes(buffered.body))


class McpRoute(Route):
    """Route that handles all HTTP methods on its path so `McpGate` returns its own 405."""

    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        match, child_scope = super().matches(scope)
        if match is not Match.NONE:
            child_scope = {**child_scope, "route": self}
        return match, child_scope
