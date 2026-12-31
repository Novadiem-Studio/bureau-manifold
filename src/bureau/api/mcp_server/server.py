"""Low-level `mcp` 2.3.0 Streamable HTTP server for Bureau: Manifold (AC-3).

Built on `mcp.server.lowlevel.server.Server` + `StreamableHTTPSessionManager(stateless=True,
json_response=True)` rather than `MCPServer` so:
1. Logging configuration is never mutated globally.
2. `ValidationError` and domain exceptions map to fixed error messages without echoing caller
   arguments or internal tracebacks.
3. Long-lived `subscriptions/listen` streams are not registered (`METHOD_NOT_FOUND`).
"""

from __future__ import annotations

import importlib.metadata
import json
from collections.abc import AsyncIterator, Awaitable, Callable, MutableMapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import anyio
import anyio.to_thread
import mcp_types as types
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel.server import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import ValidationError

from bureau.api.mcp_server.guide import get_guide
from bureau.api.mcp_server.tools import (
    INSTRUCTIONS,
    SERVER_NAME,
    TOOLS,
    TOOLS_BY_NAME,
    ArtifactDiffArgs,
    ArtifactGetArgs,
    CheckpointDecideArgs,
    CheckpointListArgs,
    GuideGetArgs,
    InterviewAnswerArgs,
    InterviewFinishArgs,
    InterviewStartArgs,
    ProjectListArgs,
    ProjectUpsertArgs,
    RunCreateArgs,
    RunGetArgs,
    RunListArgs,
    RunMessageArgs,
    RunUpdateArgs,
    ToolArguments,
)
from bureau.api.serializers import (
    serialize_artifact,
    serialize_artifact_diff,
    serialize_checkpoint,
    serialize_command,
    serialize_interview_finish,
    serialize_interview_start,
    serialize_interview_state,
    serialize_project,
    serialize_run,
    serialize_run_detail,
)
from bureau.exceptions import BureauError
from bureau.models import ProjectGate
from bureau.providers.external_context import (
    ExternalContextBridge,
    NullExternalContextBridge,
)
from bureau.providers.webhook_notifier import NullWebhookNotifier, WebhookNotifier
from bureau.repositories.protocols import Store
from bureau.services import control_plane, interviews

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
Context = ServerRequestContext[Any, Any]

REQUEST_MAX_BYTES = 65_536
RESULT_MAX_BYTES = 262_144
TOOL_SLOTS = 8
SLOT_WAIT_SECONDS = 5.0
MAX_WAITING_CALLS = 32

FIXED_ERROR_MESSAGES: dict[str, str] = {
    "invalid_request": "The request or its arguments were refused.",
    "not_found": "The requested project, run, checkpoint, or artifact does not exist.",
    "conflict": "A record with this identifier already exists.",
    "wrong_phase": "The run is not at the interview step this action needs.",
    "spec_incomplete": (
        "Every required spec slot needs an answer before the interview can finish."
    ),
    "packet_integrity": "The review packet failed clean-room integrity checks.",
    "gate_pairing": "Terminal SHA pairing between gates and cold review is incomplete.",
    "storage_unavailable": "The database is temporarily unavailable.",
    "result_too_large": "The requested artifact or response exceeds the MCP payload limit.",
    "busy": "The server is busy right now. Try again shortly.",
    "internal": "An unexpected internal error occurred.",
}


def tool_error(code: str) -> types.CallToolResult:
    msg = FIXED_ERROR_MESSAGES.get(code, FIXED_ERROR_MESSAGES["internal"])
    return types.CallToolResult(
        is_error=True,
        content=[types.TextContent(text=f"{code}: {msg}")],
        structured_content={"error": code},
    )


def tool_result(payload: dict[str, Any]) -> types.CallToolResult:
    text = json.dumps(payload, separators=(",", ":"))
    if len(text.encode("utf-8")) > RESULT_MAX_BYTES:
        return tool_error("result_too_large")
    return types.CallToolResult(
        content=[types.TextContent(text=text)],
        structured_content=payload,
    )


def _error_code(exc: Exception) -> str:
    if isinstance(exc, BureauError):
        return exc.code if exc.code in FIXED_ERROR_MESSAGES else "internal"
    return "internal"


def _parse_arguments(params: types.CallToolRequestParams) -> ToolArguments | str:
    defn = TOOLS_BY_NAME.get(params.name)
    if defn is None:
        return "invalid_request"
    try:
        return defn.model.model_validate(params.arguments or {})
    except ValidationError:
        return "invalid_request"


def _dispatch_sync(
    store: Store, bridge: ExternalContextBridge, notifier: WebhookNotifier, args: ToolArguments
) -> dict[str, Any]:
    # Runs in an `anyio.to_thread` worker: the bridge drives its own `anyio.run`.
    match args:
        case ProjectListArgs():
            projects = control_plane.list_projects(store, limit=args.limit)
            return {"projects": [serialize_project(p) for p in projects]}
        case ProjectUpsertArgs():
            proj = control_plane.upsert_project(
                store,
                slug=args.slug,
                github_repo=args.github_repo,
                default_base_branch=args.default_base_branch,
                allow_third_party_review=args.allow_third_party_review,
                ci_covers_full_suite=args.ci_covers_full_suite,
                gates=[
                    ProjectGate(name=g.name, command=g.command, local_only=g.local_only)
                    for g in args.gates
                ],
                stack_tags=args.stack_tags,
            )
            return {"project": serialize_project(proj)}
        case InterviewStartArgs():
            started = interviews.start_interview(
                store,
                bridge,
                slug=args.slug,
                project_slug=args.project_slug,
                title=args.title,
                workflow=args.workflow,
                runtime=args.runtime,
                full_tilt=args.full_tilt,
                issue_number=args.issue_number,
                initial_prompt=args.initial_prompt,
                source="mcp",
            )
            return serialize_interview_start(started)
        case InterviewAnswerArgs():
            state = interviews.answer_interview(
                store,
                run_slug=args.run_slug,
                answers=[(a.slot, a.value) for a in args.answers],
                question=args.question,
                source="mcp",
            )
            return serialize_interview_state(state)
        case InterviewFinishArgs():
            finished = interviews.finish_interview(
                store, run_slug=args.run_slug, notifier=notifier
            )
            return serialize_interview_finish(finished)
        case RunCreateArgs():
            run = control_plane.create_run(
                store,
                slug=args.slug,
                project_slug=args.project_slug,
                title=args.title,
                workflow=args.workflow,
                runtime=args.runtime,
                full_tilt=args.full_tilt,
                issue_number=args.issue_number,
                initial_prompt=args.initial_prompt,
                source="mcp",
                target_branch=args.target_branch,
                target_pr_number=args.target_pr_number,
            )
            return {"run": serialize_run(run)}
        case RunListArgs():
            runs = control_plane.list_runs(
                store,
                status=args.status,
                project_slug=args.project_slug,
                limit=args.limit,
            )
            return {"runs": [serialize_run(r) for r in runs]}
        case RunGetArgs():
            detail = control_plane.get_run_detail(store, args.run_slug)
            return serialize_run_detail(detail)
        case RunMessageArgs():
            cmd = control_plane.send_run_message(
                store,
                run_slug=args.run_slug,
                message=args.message,
                source="mcp",
            )
            return {"command": serialize_command(cmd)}
        case RunUpdateArgs():
            updated = control_plane.update_run(
                store,
                run_slug=args.run_slug,
                action=args.action,
                value=args.value,
                source="mcp",
            )
            return {"run": serialize_run(updated)}
        case CheckpointListArgs():
            cps = control_plane.list_checkpoints(
                store, run_slug=args.run_slug, open_only=args.open_only
            )
            return {"checkpoints": [serialize_checkpoint(cp) for cp in cps]}
        case CheckpointDecideArgs():
            cp, applied = control_plane.decide_checkpoint(
                store,
                checkpoint_id=args.checkpoint_id,
                decision=args.decision,
                source="mcp",
            )
            return {"checkpoint": serialize_checkpoint(cp), "applied": applied}
        case ArtifactGetArgs():
            art = control_plane.get_artifact(
                store,
                run_slug=args.run_slug,
                kind=args.kind,
                name=args.name,
                version_no=args.version_no,
            )
            return {"artifact": serialize_artifact(art, include_content=True)}
        case ArtifactDiffArgs():
            diff = control_plane.diff_artifacts(
                store,
                run_slug=args.run_slug,
                kind=args.kind,
                name=args.name,
                from_version=args.from_version,
                to_version=args.to_version,
            )
            return serialize_artifact_diff(diff)
    raise TypeError("unhandled tool argument type")


@dataclass
class McpSurface:
    server: Server[Any]
    store: Store
    external_context: ExternalContextBridge = field(default_factory=NullExternalContextBridge)
    notifier: WebhookNotifier = field(default_factory=NullWebhookNotifier)
    waiting: int = 0
    _slots: anyio.Semaphore | None = field(default=None, repr=False)
    _manager: StreamableHTTPSessionManager | None = field(default=None, repr=False)

    @asynccontextmanager
    async def run(self) -> AsyncIterator[None]:
        manager = StreamableHTTPSessionManager(
            app=self.server,
            stateless=True,
            json_response=True,
            security_settings=TransportSecuritySettings(enable_dns_rebinding_protection=False),
            max_request_body_size=REQUEST_MAX_BYTES,
        )
        self._slots = anyio.Semaphore(TOOL_SLOTS, max_value=TOOL_SLOTS)
        self.waiting = 0
        try:
            async with manager.run():
                self._manager = manager
                yield
        finally:
            self._manager = None
            self._slots = None

    async def handle_request(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self._manager is None:
            raise RuntimeError("MCP surface is not running")
        await self._manager.handle_request(scope, receive, send)

    async def call_tool(
        self, ctx: Context, params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        _ = ctx
        try:
            return await self._call_tool_inner(params)
        except Exception as exc:
            return tool_error(_error_code(exc))

    async def _call_tool_inner(
        self, params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        parsed = _parse_arguments(params)
        if isinstance(parsed, str):
            return tool_error(parsed)
        if isinstance(parsed, GuideGetArgs):
            return tool_result(get_guide(parsed.topic))

        slots = self._slots
        if slots is None:
            return tool_error("internal")
        if slots.value == 0 and self.waiting >= MAX_WAITING_CALLS:
            return tool_error("busy")
        self.waiting += 1
        try:
            with anyio.fail_after(SLOT_WAIT_SECONDS):
                await slots.acquire()
        except TimeoutError:
            return tool_error("busy")
        finally:
            self.waiting -= 1

        try:
            payload = await anyio.to_thread.run_sync(
                _dispatch_sync, self.store, self.external_context, self.notifier, parsed
            )
        except Exception as exc:
            return tool_error(_error_code(exc))
        finally:
            slots.release()
        return tool_result(payload)


def build_mcp_surface(
    store: Store,
    *,
    external_context: ExternalContextBridge | None = None,
    notifier: WebhookNotifier | None = None,
) -> McpSurface:
    listing = types.ListToolsResult(tools=[d.tool for d in TOOLS])

    async def on_list_tools(
        ctx: Context, params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        _ = (ctx, params)
        return listing

    surface: McpSurface

    async def on_call_tool(
        ctx: Context, params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        return await surface.call_tool(ctx, params)

    try:
        version = importlib.metadata.version("bureau-manifold")
    except importlib.metadata.PackageNotFoundError:
        version = "2.0.0a1"

    server: Server[Any] = Server(
        SERVER_NAME,
        version=version,
        instructions=INSTRUCTIONS,
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )
    surface = McpSurface(
        server=server,
        store=store,
        external_context=(
            external_context if external_context is not None else NullExternalContextBridge()
        ),
        notifier=notifier if notifier is not None else NullWebhookNotifier(),
    )
    return surface
