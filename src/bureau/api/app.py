"""FastAPI control-plane + bare-root MCP application factory.

No `from __future__ import annotations` here so FastAPI resolves route annotations directly at
runtime. Serves:
- Bare-root MCP at `POST /` (for dedicated `mcp.<domain>` hosts) and `POST /mcp` alias.
- REST JSON control-plane routes under `/v1/*`.
"""

import json
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from jwt import PyJWKClient
from pydantic import BaseModel, ConfigDict, Field, StrictInt, TypeAdapter, ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from bureau.api.auth import AuthConfig, BearerAuthMiddleware, TokenVerifier
from bureau.api.mcp_server.gate import McpGate, McpRoute
from bureau.api.mcp_server.server import REQUEST_MAX_BYTES, build_mcp_surface
from bureau.api.serializers import (
    serialize_artifact,
    serialize_artifact_diff,
    serialize_checkpoint,
    serialize_command,
    serialize_interview_finish,
    serialize_interview_start,
    serialize_interview_state,
    serialize_probe,
    serialize_project,
    serialize_routing_policy,
    serialize_run,
    serialize_run_detail,
    serialize_telemetry,
)
from bureau.exceptions import (
    BureauError,
    ConflictError,
    GatePairingError,
    InvalidRequestError,
    NotFoundError,
    PacketIntegrityError,
    ProbesDisabledError,
    StorageUnavailableError,
    UnauthenticatedError,
)
from bureau.models import ArtifactKind, HostMetrics, ProjectGate, RunStatus, RuntimeId, WorkflowId
from bureau.providers.external_context import (
    ExternalContextBridge,
    NullExternalContextBridge,
)
from bureau.providers.host_metrics import read_host_metrics
from bureau.providers.http_probe import HttpProbeClient
from bureau.providers.webhook_notifier import NullWebhookNotifier, WebhookNotifier
from bureau.repositories.protocols import Store
from bureau.rules.interview import SpecSlot
from bureau.rules.webhooks import (
    SIGNATURE_HEADER,
    WEBHOOK_SECRET_MIN_BYTES,
    signature_matches,
)
from bureau.services import control_plane, interviews, ops, webhooks


class GatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=63, pattern=r"^[a-z0-9][a-z0-9_-]{0,62}$")
    command: str = Field(min_length=1, max_length=1000)
    local_only: bool = False


class ProjectUpsertBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slug: str = Field(min_length=1, max_length=63, pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    github_repo: str = Field(
        min_length=3, max_length=200, pattern=r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$"
    )
    default_base_branch: str = Field(default="main", min_length=1, max_length=128)
    allow_third_party_review: bool = False
    ci_covers_full_suite: bool = False
    gates: list[GatePayload] = Field(default_factory=list)
    stack_tags: list[
        Annotated[str, Field(min_length=1, max_length=63, pattern=r"^[a-z0-9][a-z0-9_-]{0,62}$")]
    ] = Field(default_factory=list)


class _NewRunBody(BaseModel):
    """Fields shared by `POST /v1/runs` and `POST /v1/interviews`."""

    model_config = ConfigDict(extra="forbid")
    slug: str = Field(min_length=1, max_length=95, pattern=r"^[a-z0-9][a-z0-9-]{0,94}$")
    project_slug: str = Field(min_length=1, max_length=63)
    title: str = Field(min_length=1, max_length=300)
    workflow: WorkflowId = "build-review-cold"
    runtime: RuntimeId = "claude"
    full_tilt: bool = False
    issue_number: int | None = Field(default=None, ge=1)
    initial_prompt: str = Field(default="", max_length=20000)


class RunCreateBody(_NewRunBody):
    # code-review only; the service checks which workflow may take them.
    target_branch: str | None = Field(default=None, max_length=200)
    # Strict like the MCP schema: lax mode would take `true`, "42" and 42.0 as PR numbers.
    target_pr_number: Annotated[StrictInt, Field(ge=1)] | None = None


class InterviewStartBody(_NewRunBody):
    """The shared new-run fields, without review targets; the run starts at the interview step."""


class SlotAnswerPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slot: SpecSlot
    # A cheap character pre-filter; the JSON-escaped byte cap in rules/interview.py decides.
    value: str = Field(max_length=8000)


class InterviewAnswerBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answers: list[SlotAnswerPayload] = Field(min_length=1, max_length=5)
    question: str = Field(default="", max_length=2000)


class RunMessageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=10000)


class RunActionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["pause", "resume", "cancel", "set_full_tilt", "shift_workflow"]
    value: str = Field(default="", max_length=200)


class CheckpointDecideBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: str = Field(min_length=1, max_length=2000)


class ProbeUpsertBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slug: str = Field(min_length=1, max_length=63, pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    display_name: str = Field(min_length=1, max_length=120)
    target_url: str = Field(min_length=1, max_length=2000)
    expected_status: int = Field(default=200, ge=100, le=599)
    enabled: bool = True


DELIVERY_KEY_PATTERN = r"^[A-Za-z0-9._:-]{1,128}$"
WEBHOOK_ACTOR_PATTERN = r"^[A-Za-z0-9._@:-]{1,64}$"


class WebhookCheckpointDecideBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["checkpoint_decide"]
    delivery_key: str = Field(pattern=DELIVERY_KEY_PATTERN)
    # strict: JSON `true` would otherwise coerce to checkpoint 1.
    checkpoint_id: int = Field(ge=1, strict=True)
    decision: str = Field(min_length=1, max_length=2000)
    actor: str = Field(default="webhook", pattern=WEBHOOK_ACTOR_PATTERN)


class WebhookRunMessageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["run_message"]
    delivery_key: str = Field(pattern=DELIVERY_KEY_PATTERN)
    run_slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,94}$")
    message: str = Field(min_length=1, max_length=10000)
    actor: str = Field(default="webhook", pattern=WEBHOOK_ACTOR_PATTERN)


WEBHOOK_INBOUND_BODY: TypeAdapter[WebhookCheckpointDecideBody | WebhookRunMessageBody] = (
    TypeAdapter(
        Annotated[
            WebhookCheckpointDecideBody | WebhookRunMessageBody,
            Field(discriminator="action"),
        ]
    )
)


def _inbound_action(
    body: WebhookCheckpointDecideBody | WebhookRunMessageBody,
) -> webhooks.InboundAction:
    if isinstance(body, WebhookCheckpointDecideBody):
        return webhooks.InboundCheckpointDecide(
            delivery_key=body.delivery_key,
            checkpoint_id=body.checkpoint_id,
            decision=body.decision,
            actor=body.actor,
        )
    return webhooks.InboundRunMessage(
        delivery_key=body.delivery_key,
        run_slug=body.run_slug,
        message=body.message,
        actor=body.actor,
    )


def _http_status_for_error(exc: BureauError) -> int:
    if isinstance(exc, UnauthenticatedError):
        return 401
    if isinstance(exc, ProbesDisabledError):
        return 403
    if isinstance(exc, NotFoundError):
        return 404
    if isinstance(exc, ConflictError):
        return 409
    if isinstance(exc, (InvalidRequestError, PacketIntegrityError, GatePairingError)):
        return 400
    if isinstance(exc, StorageUnavailableError):
        return 503
    return 500


class ValidationErrorField(BaseModel):
    """One entry of a sanitized 422: where the problem is and pydantic's message, nothing else."""

    model_config = ConfigDict(extra="forbid")
    loc: list[str | int]
    msg: str


class ValidationErrorBody(BaseModel):
    """The one 422 shape on every route; it builds the response and the published schema."""

    model_config = ConfigDict(extra="forbid")
    error: Literal["invalid_request"]
    fields: list[ValidationErrorField]


OPENAPI_REF_TEMPLATE = "#/components/schemas/{model}"
# FastAPI 0.165 (`fastapi/routing.py`) answers any body-parse failure other than a JSON decode
# error (invalid UTF-8, nesting past the recursion limit) with this fixed 400 detail.
FASTAPI_BODY_PARSE_DETAIL = "There was an error parsing the body"
BODY_PARSE_FAILED_MSG = "Body could not be parsed"


def _sanitized_field(error: Mapping[str, Any]) -> ValidationErrorField:
    """Only `loc` and `msg` leave: pydantic's `input`, `ctx` and `url` can carry caller values."""
    loc = [part if type(part) is int else str(part) for part in error.get("loc", ())]
    # The last element of an unknown key's loc is the caller's own key name.
    if error.get("type") == "extra_forbidden" and loc:
        loc = loc[:-1]
    return ValidationErrorField(loc=loc, msg=str(error.get("msg", "")))


def _invalid_request_response(fields: list[ValidationErrorField]) -> JSONResponse:
    body = ValidationErrorBody(error="invalid_request", fields=fields)
    return JSONResponse(status_code=422, content=body.model_dump(mode="json"))


def _sanitize_422_schemas(schema: dict[str, Any]) -> None:
    """Point the shared 422 component at `ValidationErrorBody`'s own schema, in place.

    Every route's generated 422 response refers to `HTTPValidationError`, so replacing that one
    component covers them all. The model's `$defs` become sibling components, and FastAPI's
    default `ValidationError` component is dropped once nothing refers to it any more.
    """
    schemas = schema.get("components", {}).get("schemas")
    if not schemas or "HTTPValidationError" not in schemas:
        return
    body = ValidationErrorBody.model_json_schema(
        ref_template=OPENAPI_REF_TEMPLATE, mode="serialization"
    )
    schemas.update(body.pop("$defs", {}))
    schemas["HTTPValidationError"] = body
    if '"#/components/schemas/ValidationError"' not in json.dumps(schema):
        schemas.pop("ValidationError", None)


def create_app(
    store: Store,
    *,
    close_store_on_shutdown: bool = False,
    external_context: ExternalContextBridge | None = None,
    webhook_secret: bytes | None = None,
    notifier: WebhookNotifier | None = None,
    probe_client: HttpProbeClient | None = None,
    host_reader: Callable[[], HostMetrics] | None = None,
    auth: AuthConfig | None = None,
    jwks_client: PyJWKClient | None = None,
) -> FastAPI:
    if webhook_secret is not None and len(webhook_secret) < WEBHOOK_SECRET_MIN_BYTES:
        raise InvalidRequestError("webhook secret is too short")
    # No env read here: the production entrypoint builds the bridge and the notifier.
    bridge: ExternalContextBridge = (
        external_context if external_context is not None else NullExternalContextBridge()
    )
    cards: WebhookNotifier = notifier if notifier is not None else NullWebhookNotifier()
    surface = build_mcp_surface(store, external_context=bridge, notifier=cards)
    prober: HttpProbeClient = probe_client if probe_client is not None else HttpProbeClient()
    read_host: Callable[[], HostMetrics] = (
        host_reader if host_reader is not None else read_host_metrics
    )

    # Open mode is exactly "no AuthConfig reached create_app" (R-12, D-13): anyone could then
    # point the server at an internal address, so the two routes that make it fetch refuse.
    # As a route dependency it runs before body validation, the store and any fetch.
    def require_probe_fetch() -> None:
        if auth is None:
            raise ProbesDisabledError("probe fetches are disabled in open mode")

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            async with surface.run():
                yield
        finally:
            if close_store_on_shutdown:
                store.close()

    app = FastAPI(title="The Bureau: Manifold", version="2.0.0a1", lifespan=lifespan)
    if auth is not None:
        # Wraps every route, `/`, `/mcp` and the docs included; only EXEMPT_PATHS pass bare.
        # `jwks_client` is the only JWKS seam and is ignored in open mode.
        app.add_middleware(
            BearerAuthMiddleware, verifier=TokenVerifier(auth, jwks_client=jwks_client)
        )

    @app.exception_handler(BureauError)
    async def handle_bureau_error(_req: Request, exc: BureauError) -> JSONResponse:
        status_code = _http_status_for_error(exc)
        return JSONResponse(
            status_code=status_code,
            content={"error": exc.code},
            headers={"www-authenticate": "Bearer"} if status_code == 401 else None,
        )

    default_openapi = app.openapi

    def openapi_with_sanitized_422() -> dict[str, Any]:
        # FastAPI caches the generated dict, so the swap lands once and stays.
        schema = default_openapi()
        _sanitize_422_schemas(schema)
        return schema

    # Safe: FastAPI documents replacing `app.openapi` as the way to customise the schema.
    app.openapi = openapi_with_sanitized_422  # type: ignore[method-assign]

    # Body (malformed JSON included), query and path errors on every route (issue #8).
    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_req: Request, exc: RequestValidationError) -> JSONResponse:
        return _invalid_request_response([_sanitized_field(error) for error in exc.errors()])

    # FastAPI raises its body-parse 400 as Starlette's HTTPException, so this replaces FastAPI's
    # default handler for that class. Only the body-parse 400 becomes the sanitized 422; every
    # other HTTPException (404, 405, any route's own) goes to FastAPI's default unchanged.
    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(req: Request, exc: StarletteHTTPException) -> Response:
        if exc.status_code == 400 and exc.detail == FASTAPI_BODY_PARSE_DETAIL:
            return _invalid_request_response(
                [ValidationErrorField(loc=["body"], msg=BODY_PARSE_FAILED_MSG)]
            )
        return await http_exception_handler(req, exc)

    @app.get("/v1/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "release": "manifold"}

    @app.get("/v1/projects")
    def get_projects(limit: Annotated[int, Query(ge=1, le=200)] = 50) -> dict[str, Any]:
        projects = control_plane.list_projects(store, limit=limit)
        return {"projects": [serialize_project(p) for p in projects]}

    @app.post("/v1/projects", status_code=201)
    def post_project(body: ProjectUpsertBody) -> dict[str, Any]:
        project = control_plane.upsert_project(
            store,
            slug=body.slug,
            github_repo=body.github_repo,
            default_base_branch=body.default_base_branch,
            allow_third_party_review=body.allow_third_party_review,
            ci_covers_full_suite=body.ci_covers_full_suite,
            gates=[
                ProjectGate(name=g.name, command=g.command, local_only=g.local_only)
                for g in body.gates
            ],
            stack_tags=body.stack_tags,
        )
        return {"project": serialize_project(project)}

    @app.get("/v1/runs")
    def get_runs(
        status: RunStatus | None = None,
        project_slug: str | None = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> dict[str, Any]:
        runs = control_plane.list_runs(
            store, status=status, project_slug=project_slug, limit=limit
        )
        return {"runs": [serialize_run(r) for r in runs]}

    @app.post("/v1/runs", status_code=201)
    def post_run(body: RunCreateBody) -> dict[str, Any]:
        run = control_plane.create_run(
            store,
            slug=body.slug,
            project_slug=body.project_slug,
            title=body.title,
            workflow=body.workflow,
            runtime=body.runtime,
            full_tilt=body.full_tilt,
            issue_number=body.issue_number,
            initial_prompt=body.initial_prompt,
            source="web",
            target_branch=body.target_branch,
            target_pr_number=body.target_pr_number,
        )
        return {"run": serialize_run(run)}

    # The three interview handlers stay sync `def`: FastAPI runs them in its threadpool, which the
    # bridge's `anyio.run` needs. As `async def` the bridge call would degrade to text=null.
    @app.post("/v1/interviews", status_code=201)
    def post_interview(body: InterviewStartBody) -> dict[str, Any]:
        started = interviews.start_interview(
            store,
            bridge,
            slug=body.slug,
            project_slug=body.project_slug,
            title=body.title,
            workflow=body.workflow,
            runtime=body.runtime,
            full_tilt=body.full_tilt,
            issue_number=body.issue_number,
            initial_prompt=body.initial_prompt,
            source="web",
        )
        return serialize_interview_start(started)

    @app.post("/v1/interviews/{run_slug}/answers")
    def post_interview_answers(run_slug: str, body: InterviewAnswerBody) -> dict[str, Any]:
        state = interviews.answer_interview(
            store,
            run_slug=run_slug,
            answers=[(a.slot, a.value) for a in body.answers],
            question=body.question,
            source="web",
        )
        return serialize_interview_state(state)

    @app.post("/v1/interviews/{run_slug}/finish")
    def post_interview_finish(run_slug: str) -> dict[str, Any]:
        finished = interviews.finish_interview(store, run_slug=run_slug, notifier=cards)
        return serialize_interview_finish(finished)

    @app.get("/v1/runs/{run_slug}")
    def get_run(run_slug: str) -> dict[str, Any]:
        detail = control_plane.get_run_detail(store, run_slug)
        return serialize_run_detail(detail)

    @app.post("/v1/runs/{run_slug}/messages")
    def post_run_message(run_slug: str, body: RunMessageBody) -> dict[str, Any]:
        cmd = control_plane.send_run_message(
            store, run_slug=run_slug, message=body.message, source="web"
        )
        return {"command": serialize_command(cmd)}

    @app.post("/v1/runs/{run_slug}/actions")
    def post_run_action(run_slug: str, body: RunActionBody) -> dict[str, Any]:
        updated = control_plane.update_run(
            store,
            run_slug=run_slug,
            action=body.action,
            value=body.value,
            source="web",
        )
        return {"run": serialize_run(updated)}

    @app.get("/v1/runs/{run_slug}/checkpoints")
    def get_run_checkpoints(run_slug: str, open_only: bool = True) -> dict[str, Any]:
        cps = control_plane.list_checkpoints(store, run_slug=run_slug, open_only=open_only)
        return {"checkpoints": [serialize_checkpoint(cp) for cp in cps]}

    @app.post("/v1/checkpoints/{checkpoint_id}/decide")
    def post_checkpoint_decide(
        checkpoint_id: int, body: CheckpointDecideBody
    ) -> dict[str, Any]:
        cp, applied = control_plane.decide_checkpoint(
            store,
            checkpoint_id=checkpoint_id,
            decision=body.decision,
            source="web",
        )
        return {"checkpoint": serialize_checkpoint(cp), "applied": applied}

    @app.get("/v1/runs/{run_slug}/artifacts/{kind}/{name}")
    def get_run_artifact(
        run_slug: str,
        kind: ArtifactKind,
        name: str,
        version_no: Annotated[int | None, Query(ge=1)] = None,
    ) -> dict[str, Any]:
        art = control_plane.get_artifact(
            store,
            run_slug=run_slug,
            kind=kind,
            name=name,
            version_no=version_no,
        )
        return {"artifact": serialize_artifact(art, include_content=True)}

    @app.get("/v1/runs/{run_slug}/artifacts/{kind}/{name}/diff")
    def get_run_artifact_diff(
        run_slug: str,
        kind: ArtifactKind,
        name: str,
        from_version: Annotated[int, Query(ge=1)],
        to_version: Annotated[int, Query(ge=1)],
    ) -> dict[str, Any]:
        diff = control_plane.diff_artifacts(
            store,
            run_slug=run_slug,
            kind=kind,
            name=name,
            from_version=from_version,
            to_version=to_version,
        )
        return serialize_artifact_diff(diff)

    @app.get("/v1/ops/probes")
    def get_probes(limit: Annotated[int, Query(ge=1, le=200)] = 200) -> dict[str, Any]:
        probes = ops.list_probes(store, limit=limit)
        return {"probes": [serialize_probe(p) for p in probes]}

    @app.post(
        "/v1/ops/probes", status_code=201, dependencies=[Depends(require_probe_fetch)]
    )
    def post_probe(body: ProbeUpsertBody) -> dict[str, Any]:
        probe = ops.upsert_probe(
            store,
            slug=body.slug,
            display_name=body.display_name,
            target_url=body.target_url,
            expected_status=body.expected_status,
            enabled=body.enabled,
        )
        return {"probe": serialize_probe(probe)}

    @app.post("/v1/ops/probes/run", dependencies=[Depends(require_probe_fetch)])
    def post_probes_run() -> dict[str, Any]:
        probes = ops.run_probes(store, prober)
        return {"probes": [serialize_probe(p) for p in probes]}

    @app.delete("/v1/ops/probes/{slug}")
    def delete_probe(slug: str) -> dict[str, Any]:
        ops.delete_probe(store, slug)
        return {"deleted": True}

    @app.get("/v1/ops/telemetry")
    def get_telemetry() -> dict[str, Any]:
        snapshot, host = ops.telemetry(store, read_host)
        return serialize_telemetry(snapshot, host)

    # Read-only, so no probe-fetch dependency: it answers in open mode too.
    @app.get("/v1/ops/routing")
    def get_routing() -> dict[str, Any]:
        return serialize_routing_policy(ops.routing_policy(store))

    # Reads the raw body itself: the signature covers the exact bytes, and it is checked
    # before any parsing, so an unsigned caller never reaches the schema or the store.
    @app.post("/v1/webhooks/inbound")
    async def post_webhook_inbound(request: Request) -> JSONResponse:
        buf = bytearray()
        async for chunk in request.stream():
            buf.extend(chunk)
            if len(buf) > REQUEST_MAX_BYTES:
                return JSONResponse(status_code=413, content={"error": "payload_too_large"})
        body = bytes(buf)
        # No secret configured: every call is refused, never accepted unsigned.
        if webhook_secret is None or not signature_matches(
            webhook_secret, "inbound", body, request.headers.get(SIGNATURE_HEADER)
        ):
            raise UnauthenticatedError("signature missing or invalid")
        try:
            parsed = WEBHOOK_INBOUND_BODY.validate_json(body)
        except ValidationError:
            # `from None`: the validation detail holds caller input and must not travel.
            raise InvalidRequestError("webhook body refused") from None
        status = await run_in_threadpool(webhooks.apply_inbound, store, _inbound_action(parsed))
        return JSONResponse(status_code=200, content={"status": status})

    mcp_gate = McpGate(surface)
    app.router.routes.append(McpRoute("/", endpoint=mcp_gate))
    app.router.routes.append(McpRoute("/mcp", endpoint=mcp_gate))
    return app
