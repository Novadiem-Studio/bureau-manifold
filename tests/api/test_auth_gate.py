"""Bearer JWT gate over the whole app (AC-9, AC-15(b) C3a half).

With an `AuthConfig`, every path outside the exempt pair refuses a bad credential with the one
fixed 401 (body, `www-authenticate: Bearer`, no configured value anywhere) before any route or
store code runs. Valid HS256, RS256 and ES256 tokens reach the handler. Keys, secrets and hosts
are invented; JWKS mode is served from memory, so nothing leaves the process.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, cast

import anyio
import anyio.to_thread
import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from fastapi import WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from bureau.api.app import create_app
from bureau.api.auth import AUTH_VERIFY_THREADS, AuthConfig
from bureau.models import Command, HealthProbe, ProbeOutcome, Run
from bureau.providers.http_probe import HttpProbeClient
from bureau.repositories.protocols import Store
from bureau.rules.webhooks import SIGNATURE_HEADER, sign_body
from tests.api._auth_tokens import (
    AUDIENCE,
    EC_KID,
    HS_AUTH,
    HS_SECRET,
    ISSUER,
    JWKS_AUTH,
    JWKS_URL,
    RSA_KEY,
    RSA_KID,
    CountingJwksClient,
    bearer_headers,
    claims,
    ec_token,
    rsa_token,
)

BASE_URL = "https://api.thebureau.invalid"
UNAUTHORIZED = b'{"error":"unauthorized"}'
WEBHOOK_SECRET = b"atlas-invented-webhook-secret-7f3a-0123"
OTHER_SECRET = b"atlas-invented-other-secret-7f3a-98765"
STATUS_URL = "https://status.atlas-service.invalid/healthz"
NOW = datetime(2026, 12, 7, tzinfo=UTC)
RUN_SLUG = "20261207-atlas-auth"
SECRETS_SHOWN = (ISSUER, AUDIENCE, HS_SECRET.decode(), JWKS_URL, RSA_KID, EC_KID)

PATHS = [
    pytest.param("GET", "/v1/projects", id="get-projects"),
    pytest.param("GET", "/v1/runs", id="get-runs"),
    pytest.param("POST", "/v1/runs", id="post-runs"),
    pytest.param("GET", "/v1/ops/telemetry", id="get-telemetry"),
    pytest.param("GET", "/v1/ops/probes", id="get-probes"),
    pytest.param("POST", "/v1/ops/probes", id="post-probes"),
    pytest.param("POST", "/v1/ops/probes/run", id="post-probes-run"),
    pytest.param("DELETE", "/v1/ops/probes/atlas", id="delete-probe"),
    pytest.param("POST", "/", id="mcp-root"),
    pytest.param("POST", "/mcp", id="mcp-alias"),
    pytest.param("GET", "/openapi.json", id="openapi"),
]


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _hs256_with_public_key_bytes() -> str:
    # Built by hand: pyjwt's encoder refuses a PEM public key as an HMAC secret, and the test
    # must not depend on that guard.
    pem = RSA_KEY.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    header = _b64(json.dumps({"alg": "HS256", "typ": "JWT", "kid": RSA_KID}).encode())
    payload = _b64(json.dumps(claims(JWKS_AUTH)).encode())
    signing_input = f"{header}.{payload}".encode()
    signature = _b64(hmac.new(pem, signing_input, hashlib.sha256).digest())
    return f"{header}.{payload}.{signature}"


def _hs(secret: bytes = HS_SECRET, algorithm: str = "HS256", **overrides: Any) -> str:
    return jwt.encode(claims(HS_AUTH, **overrides), secret, algorithm=algorithm)


def _bearer(token: str) -> list[tuple[str, str]]:
    return [("authorization", f"Bearer {token}")]


HS_BAD = [
    pytest.param([], id="no-header"),
    pytest.param([("authorization", "Basic x")], id="basic"),
    pytest.param([("authorization", f"Basic {_hs()}")], id="basic-scheme-valid-token"),
    pytest.param([("authorization", "Bearer")], id="bearer-no-token"),
    pytest.param(_bearer("not-a-jwt"), id="non-jwt"),
    pytest.param(_bearer(_hs(OTHER_SECRET)), id="other-secret"),
    pytest.param(_bearer(_hs(exp=int(NOW.timestamp()) - 3600)), id="expired"),
    pytest.param(_bearer(_hs(iss="https://idp-other.thebureau.invalid/")), id="wrong-iss"),
    pytest.param(_bearer(_hs(aud="https://api-other.thebureau.invalid")), id="wrong-aud"),
    pytest.param(_bearer(_hs(exp=None)), id="missing-exp"),
    pytest.param(_bearer(_hs(iss=None)), id="missing-iss"),
    pytest.param(_bearer(_hs(aud=None)), id="missing-aud"),
    pytest.param(_bearer(_hs(algorithm="HS512")), id="hs512-right-secret"),
    pytest.param(_bearer(_hs(pad="p" * 8300)), id="over-8192-bytes"),
    pytest.param(_bearer(_hs()) + _bearer(_hs()), id="two-headers"),
]
JWKS_BAD = [
    pytest.param([], id="no-header"),
    pytest.param(_bearer(_hs256_with_public_key_bytes()), id="hs256-public-key-bytes"),
    pytest.param(_bearer(rsa_token(algorithm="RS384")), id="rs384-right-key"),
    pytest.param(_bearer(rsa_token(algorithm="PS256")), id="ps256-right-key"),
    pytest.param(_bearer(rsa_token(exp=None)), id="missing-exp"),
    pytest.param(_bearer(rsa_token(kid="kid-junk-0001")), id="unknown-kid"),
    pytest.param(_bearer(rsa_token(kid=None)), id="no-kid"),
    pytest.param(_bearer(_hs()), id="hs256-config-secret"),
]


def _probe(probe_id: int, slug: str) -> HealthProbe:
    return HealthProbe(
        id=probe_id,
        slug=slug,
        display_name=slug.title(),
        target_url=STATUS_URL,
        expected_status=200,
        enabled=True,
        created_at=NOW,
        last_checked_at=None,
        last_outcome=None,
        last_status=None,
        last_latency_ms=None,
        last_error_class=None,
    )


def _run() -> Run:
    return Run(
        id=7,
        slug=RUN_SLUG,
        project_id=1,
        project_slug="atlas-service",
        campaign_id=None,
        title="Auth gate fixture",
        workflow="build-review-cold",
        status="running",
        phase="coding",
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


class _StubStore:
    """Records every store call, reads included, so a refused request can assert zero calls."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.probes: dict[str, HealthProbe] = {}

    def list_projects(self, *, limit: int = 50) -> list[Any]:
        self.calls.append("list_projects")
        return []

    def get_run_by_slug(self, slug: str) -> Run | None:
        self.calls.append("get_run_by_slug")
        return _run() if slug == RUN_SLUG else None

    def append_command(self, **kwargs: Any) -> Command:
        self.calls.append("append_command")
        return Command(
            id=1,
            run_id=kwargs["run_id"],
            source=kwargs["source"],
            kind=kwargs["kind"],
            actor=kwargs["actor"],
            body_text=kwargs["body_text"],
            processed_at=None,
            created_at=NOW,
        )

    def upsert_health_probe(self, **kwargs: Any) -> HealthProbe:
        self.calls.append("upsert_health_probe")
        probe = replace(_probe(len(self.probes) + 1, kwargs["slug"]), enabled=kwargs["enabled"])
        self.probes[probe.slug] = probe
        return probe

    def list_health_probes(
        self, *, enabled_only: bool = False, limit: int = 200
    ) -> list[HealthProbe]:
        self.calls.append("list_health_probes")
        return sorted(self.probes.values(), key=lambda p: p.slug)[:limit]

    def record_probe_result(self, probe_id: int, *, outcome: ProbeOutcome, **_: Any) -> None:
        self.calls.append("record_probe_result")


class _CountingTransport:
    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.transport = httpx2.MockTransport(self._handle)

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return httpx2.Response(200, text="atlas target body")


def _client(
    stub: _StubStore,
    auth: AuthConfig,
    *,
    jwks_client: CountingJwksClient | None = None,
    counter: _CountingTransport | None = None,
) -> TestClient:
    # Safe: refused requests reach no store method, and the accepted ones reach only methods
    # `_StubStore` implements; anything else fails loudly with AttributeError (a 500).
    app = create_app(
        cast(Store, stub),
        auth=auth,
        jwks_client=jwks_client,
        webhook_secret=WEBHOOK_SECRET,
        probe_client=HttpProbeClient(transport=(counter or _CountingTransport()).transport),
    )
    return TestClient(app, base_url=BASE_URL)


def _assert_fixed_401(resp: httpx2.Response | Any) -> None:
    assert resp.status_code == 401
    assert resp.content == UNAUTHORIZED
    assert resp.headers["www-authenticate"] == "Bearer"
    assert resp.headers["content-type"] == "application/json"
    shown = [resp.text, *(f"{k}: {v}" for k, v in resp.headers.items())]
    for value in SECRETS_SHOWN:
        assert not any(value in part for part in shown)


def _send(client: TestClient, method: str, path: str, headers: list[tuple[str, str]]) -> Any:
    body = b"{}" if method == "POST" else None
    return client.request(
        method, path, content=body, headers=[("content-type", "application/json"), *headers]
    )


@pytest.mark.parametrize("headers", HS_BAD)
@pytest.mark.parametrize(("method", "path"), PATHS)
def test_hs256_mode_refuses_every_bad_credential_on_every_path(
    method: str, path: str, headers: list[tuple[str, str]]
) -> None:
    stub = _StubStore()
    _assert_fixed_401(_send(_client(stub, HS_AUTH), method, path, headers))
    assert stub.calls == []


@pytest.mark.parametrize("headers", JWKS_BAD)
@pytest.mark.parametrize(("method", "path"), PATHS)
def test_jwks_mode_refuses_every_bad_credential_on_every_path(
    method: str, path: str, headers: list[tuple[str, str]]
) -> None:
    stub = _StubStore()
    client = _client(stub, JWKS_AUTH, jwks_client=CountingJwksClient())
    _assert_fixed_401(_send(client, method, path, headers))
    assert stub.calls == []


@pytest.mark.parametrize(
    ("auth", "token"),
    [
        pytest.param(HS_AUTH, _hs(), id="hs256"),
        pytest.param(HS_AUTH, _hs(exp=int(NOW.timestamp()) + 10**9), id="hs256-far-exp"),
        pytest.param(JWKS_AUTH, rsa_token(), id="rs256"),
        pytest.param(JWKS_AUTH, ec_token(), id="es256"),
    ],
)
@pytest.mark.parametrize("scheme", ["Bearer", "bearer", "BEARER"])
def test_valid_token_reaches_the_handler(auth: AuthConfig, token: str, scheme: str) -> None:
    stub = _StubStore()
    jwks_client = CountingJwksClient() if auth.jwks_url is not None else None
    resp = _client(stub, auth, jwks_client=jwks_client).get(
        "/v1/projects", headers={"authorization": f"{scheme} {token}"}
    )
    assert (resp.status_code, resp.json()) == (200, {"projects": []})
    assert stub.calls == ["list_projects"]


def test_health_needs_no_token() -> None:
    stub = _StubStore()
    resp = _client(stub, HS_AUTH).get("/v1/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        pytest.param("GET", "/v1/healthz", id="health-suffix"),
        pytest.param("GET", "/v1/health/", id="health-slash"),
        pytest.param("POST", "/v1/webhooks/inbound/x", id="webhook-subpath"),
        pytest.param("POST", "/v1/webhooks", id="webhook-parent"),
    ],
)
def test_the_exemption_is_exact_match_only(method: str, path: str) -> None:
    stub = _StubStore()
    _assert_fixed_401(_send(_client(stub, HS_AUTH), method, path, []))
    assert stub.calls == []


def test_signed_inbound_webhook_needs_no_bearer_token() -> None:
    stub = _StubStore()
    body = json.dumps(
        {
            "action": "run_message",
            "delivery_key": "dlv-atlas-auth-0001",
            "run_slug": RUN_SLUG,
            "message": "Please also cover the export edge case",
        },
        separators=(",", ":"),
    ).encode()
    headers = {
        SIGNATURE_HEADER: sign_body(WEBHOOK_SECRET, "inbound", body),
        "content-type": "application/json",
    }
    resp = _client(stub, HS_AUTH).post("/v1/webhooks/inbound", content=body, headers=headers)
    assert (resp.status_code, resp.json()) == (200, {"status": "applied"})
    assert "append_command" in stub.calls


def test_with_a_token_probe_upsert_and_run_answer_and_fetch() -> None:
    stub, counter = _StubStore(), _CountingTransport()
    client = _client(stub, HS_AUTH, counter=counter)
    upsert = {"slug": "atlas", "display_name": "Atlas status", "target_url": STATUS_URL}

    created = client.post("/v1/ops/probes", json=upsert, headers=bearer_headers(HS_AUTH))
    assert created.status_code == 201, created.text
    ran = client.post("/v1/ops/probes/run", headers=bearer_headers(HS_AUTH))
    assert ran.status_code == 200, ran.text
    assert len(counter.requests) == 1


def test_without_a_token_probe_upsert_and_run_are_401_and_fetch_nothing() -> None:
    stub, counter = _StubStore(), _CountingTransport()
    stub.probes["atlas"] = _probe(1, "atlas")
    client = _client(stub, HS_AUTH, counter=counter)
    upsert = {"slug": "beacon", "display_name": "Beacon", "target_url": STATUS_URL}

    _assert_fixed_401(client.post("/v1/ops/probes", json=upsert))
    _assert_fixed_401(client.post("/v1/ops/probes/run"))
    assert counter.requests == []
    assert stub.calls == []


@pytest.mark.parametrize(
    "headers",
    [pytest.param({}, id="no-token"), pytest.param(bearer_headers(HS_AUTH), id="valid-token")],
)
def test_a_websocket_never_reaches_the_app(headers: dict[str, str]) -> None:
    # Fail-closed tightening of "non-http scopes pass through": a websocket route added later
    # must not skip the gate, so every websocket is closed before the app sees it.
    reached: list[str] = []
    app = create_app(cast(Store, _StubStore()), auth=HS_AUTH)

    @app.websocket("/v1/ws-probe")
    async def ws_probe(websocket: WebSocket) -> None:
        reached.append("handler")
        await websocket.accept()
        await websocket.send_text("atlas")
        await websocket.close()

    client = TestClient(app, base_url=BASE_URL)
    with (
        pytest.raises(WebSocketDisconnect) as caught,
        client.websocket_connect("/v1/ws-probe", headers=headers) as ws,
    ):
        ws.receive_text()
    assert caught.value.code == 1008
    assert reached == []


@pytest.mark.parametrize(
    ("auth", "token", "jwks"),
    [
        pytest.param(JWKS_AUTH, rsa_token(kid="kid-junk-log-0001"), True, id="jwks-unknown-kid"),
        pytest.param(
            HS_AUTH, _hs(iss="https://idp-other.thebureau.invalid/"), False, id="hs-wrong-iss"
        ),
    ],
)
def test_a_refusal_logs_only_the_exception_class_name(
    auth: AuthConfig, token: str, jwks: bool, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    # A clock that jumps past the throttle on every read, so the refresh runs and pyjwt raises
    # its own "Unable to find a signing key that matches: <kid>" (a message that names the kid).
    ticks = iter(range(0, 10**6, 31))
    jwks_client = CountingJwksClient(clock=lambda: float(next(ticks))) if jwks else None
    client = _client(_StubStore(), auth, jwks_client=jwks_client)
    _assert_fixed_401(client.get("/v1/projects", headers={"authorization": f"Bearer {token}"}))

    ours = [r for r in caplog.records if r.name == "bureau.api.auth"]
    assert ours, "a refusal is logged"
    forbidden = (*SECRETS_SHOWN, "kid-junk-log-0001", "idp-other", token)
    for record in caplog.records:
        text = record.getMessage()
        assert record.exc_info is None
        for value in forbidden:
            assert value not in text
    assert all(r.getMessage().startswith("bearer token refused: ") for r in ours)


def test_verification_runs_on_the_middlewares_own_limiter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = anyio.to_thread.run_sync
    limiters: list[Any] = []

    async def spy(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        if getattr(func, "__name__", "") == "verify":
            limiters.append(kwargs.get("limiter"))
        return await real(func, *args, **kwargs)

    monkeypatch.setattr(anyio.to_thread, "run_sync", spy)
    client = _client(_StubStore(), HS_AUTH)
    for _ in range(2):
        assert client.get("/v1/projects", headers=bearer_headers(HS_AUTH)).status_code == 200

    assert len(limiters) == 2
    first, second = limiters
    assert first is second  # one limiter, owned by the middleware
    assert isinstance(first, anyio.CapacityLimiter)
    assert first.total_tokens == AUTH_VERIFY_THREADS
