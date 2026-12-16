"""`ops.dev_token`: a 15-minute HS256 bearer the entrypoint-built app accepts (AC-6)."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import Any, cast

import jwt
import pytest
from fastapi.testclient import TestClient

from bureau.api.auth import (
    ENV_AUTH_AUDIENCE,
    ENV_AUTH_ISSUER,
    ENV_AUTH_MODE,
    ENV_JWKS_URL,
    ENV_JWT_SECRET,
    TokenVerifier,
)
from bureau.api.main import AUTH_REFUSED_MESSAGE, build_app, load_auth
from bureau.repositories import Store
from ops.dev_token import DEV_SUBJECT, JWKS_REFUSED_MESSAGE, TOKEN_TTL_SECONDS, main
from tests.api._auth_tokens import AUDIENCE, HS_SECRET, ISSUER, JWKS_URL
from tests.api.test_api_entrypoint import GATE_BASE_URL, HS_ENV, JWKS_ENV

REPO_ROOT = Path(__file__).resolve().parents[2]
SECRET_TEXT = HS_SECRET.decode("ascii")
NEVER_SHOWN = (SECRET_TEXT, ISSUER, AUDIENCE, JWKS_URL, "thebureau.invalid")


class _ProjectsStore:
    """Answers the one read `GET /v1/projects` makes and records every call."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def list_projects(self, *, limit: int = 50) -> list[Any]:
        self.calls.append("list_projects")
        return []


def test_mints_a_token_the_entrypoint_app_accepts(capsys: pytest.CaptureFixture[str]) -> None:
    issued = time.time()

    assert main([], HS_ENV, now=lambda: issued) == 0

    out, err = capsys.readouterr()
    assert err == ""
    lines = out.splitlines()
    assert len(lines) == 1 and out == lines[0] + "\n"
    token = lines[0]

    auth = load_auth(HS_ENV)
    TokenVerifier(auth).verify(token)
    payload = jwt.decode(
        token, HS_SECRET, algorithms=["HS256"], audience=AUDIENCE, issuer=ISSUER
    )
    assert set(payload) == {"iss", "aud", "sub", "iat", "exp"}
    assert payload["iss"] == ISSUER
    assert payload["aud"] == AUDIENCE
    assert payload["sub"] == DEV_SUBJECT
    assert payload["iat"] == int(issued)
    assert payload["exp"] - payload["iat"] == TOKEN_TTL_SECONDS == 900
    assert jwt.get_unverified_header(token)["alg"] == "HS256"

    store = _ProjectsStore()
    # No `with`: the context manager runs the lifespan, whose shutdown calls `store.close()`.
    client = TestClient(build_app(cast(Store, store), auth), base_url=GATE_BASE_URL)
    resp = client.get("/v1/projects", headers={"authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    assert resp.json() == {"projects": []}
    assert store.calls == ["list_projects"]
    bare = client.get("/v1/projects")
    assert bare.status_code == 401


REFUSAL_CASES: dict[str, tuple[dict[str, str], str]] = {
    "jwks": (JWKS_ENV, JWKS_REFUSED_MESSAGE),
    "open": ({ENV_AUTH_MODE: "open"}, AUTH_REFUSED_MESSAGE),
    "open_plus_secret": (
        {ENV_AUTH_MODE: "open", ENV_JWT_SECRET: SECRET_TEXT},
        AUTH_REFUSED_MESSAGE,
    ),
    "missing": ({}, AUTH_REFUSED_MESSAGE),
    "short_secret": (
        {ENV_AUTH_ISSUER: ISSUER, ENV_AUTH_AUDIENCE: AUDIENCE, ENV_JWT_SECRET: "s" * 31},
        AUTH_REFUSED_MESSAGE,
    ),
    "secret_and_jwks_both_set": (
        {
            ENV_AUTH_ISSUER: ISSUER,
            ENV_AUTH_AUDIENCE: AUDIENCE,
            ENV_JWT_SECRET: SECRET_TEXT,
            ENV_JWKS_URL: JWKS_URL,
        },
        AUTH_REFUSED_MESSAGE,
    ),
    "audience_missing": (
        {ENV_AUTH_ISSUER: ISSUER, ENV_JWT_SECRET: SECRET_TEXT},
        AUTH_REFUSED_MESSAGE,
    ),
}


@pytest.mark.parametrize(
    ("environ", "message"), list(REFUSAL_CASES.values()), ids=list(REFUSAL_CASES)
)
def test_refuses_jwks_open_missing_or_invalid(
    environ: dict[str, str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([], environ, now=lambda: 1_000_000.0) == 2

    out, err = capsys.readouterr()
    assert out == ""
    assert err == message + "\n"
    for value in NEVER_SHOWN:
        assert value not in out and value not in err


def test_module_entrypoint_refuses_with_an_empty_environment() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "ops.dev_token"],
        cwd=REPO_ROOT,
        env={},
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 2
    assert result.stdout == ""
    assert result.stderr == AUTH_REFUSED_MESSAGE + "\n"
