"""JWKS refetch throttle (AC-16, D-14d).

A burst of tokens that the cached key set cannot verify (junk `kid`, failing endpoint, no `kid`)
costs at most one fetch per 30 s window, failed attempts included. The clock is injected and
frozen; the endpoint is an in-memory JWKS behind a counting `_fetch_jwks`.
"""

from __future__ import annotations

from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from jwt import PyJWKClientConnectionError

from bureau.api.app import create_app
from bureau.api.auth import JWKS_MIN_REFETCH_SECONDS, ThrottledJwksClient, TokenVerifier
from bureau.repositories.protocols import Store
from tests.api._auth_tokens import (
    JWKS,
    JWKS_AUTH,
    CountingJwksClient,
    FrozenClock,
    rsa_token,
)

BURST = 20
UNAUTHORIZED = b'{"error":"unauthorized"}'
# Holds the real keys, none of the burst's kids.
OTHER_JWKS: dict[str, Any] = {"keys": [{**JWKS["keys"][0], "kid": "kid-atlas-rotated-0001"}]}


def _junk_kid_tokens() -> list[str]:
    return [rsa_token(kid=f"kid-junk-{i:04d}") for i in range(BURST)]


def _no_kid_tokens() -> list[str]:
    return [rsa_token(kid=None, sub=f"acme-{i}") for i in range(BURST)]


def _client_for(case: str, clock: FrozenClock) -> tuple[CountingJwksClient, list[str]]:
    if case == "junk-kid":
        return CountingJwksClient(jwks=OTHER_JWKS, clock=clock), _junk_kid_tokens()
    if case == "endpoint-error":
        error = PyJWKClientConnectionError("atlas jwks endpoint down")
        return CountingJwksClient(error=error, clock=clock), _junk_kid_tokens()
    return CountingJwksClient(jwks=OTHER_JWKS, clock=clock), _no_kid_tokens()


def _all_rejected(verifier: TokenVerifier, tokens: list[str]) -> None:
    for token in tokens:
        with pytest.raises(Exception):  # noqa: B017 - any refusal is the contract
            verifier.verify(token)


CASES = [
    pytest.param("junk-kid", id="junk-kid"),
    pytest.param("endpoint-error", id="endpoint-error"),
    pytest.param("no-kid", id="no-kid"),
]


@pytest.mark.parametrize("case", CASES)
def test_a_burst_of_unverifiable_tokens_costs_at_most_one_fetch(case: str) -> None:
    clock = FrozenClock()
    client, tokens = _client_for(case, clock)
    _all_rejected(TokenVerifier(JWKS_AUTH, jwks_client=client), tokens)
    assert client.fetches <= 1


@pytest.mark.parametrize("case", CASES)
def test_advancing_the_clock_by_the_interval_allows_exactly_one_more_fetch(case: str) -> None:
    clock = FrozenClock()
    client, tokens = _client_for(case, clock)
    verifier = TokenVerifier(JWKS_AUTH, jwks_client=client)
    _all_rejected(verifier, tokens)
    before = client.fetches

    clock.now += JWKS_MIN_REFETCH_SECONDS - 0.001
    _all_rejected(verifier, tokens)
    assert client.fetches == before

    clock.now += 0.001
    _all_rejected(verifier, tokens)
    assert client.fetches == before + 1


def test_a_failed_fetch_starts_the_interval_too() -> None:
    clock = FrozenClock()
    client = CountingJwksClient(error=PyJWKClientConnectionError("down"), clock=clock)
    verifier = TokenVerifier(JWKS_AUTH, jwks_client=client)
    _all_rejected(verifier, _junk_kid_tokens())
    assert client.fetches == 1
    # The endpoint recovers, but the window opened by the failed attempt still holds.
    client.error = None
    _all_rejected(verifier, [rsa_token()])
    assert client.fetches == 1
    clock.now += JWKS_MIN_REFETCH_SECONDS
    verifier.verify(rsa_token())
    assert client.fetches == 2


def test_a_cached_kid_verifies_with_no_further_fetch() -> None:
    clock = FrozenClock()
    client = CountingJwksClient(clock=clock)
    verifier = TokenVerifier(JWKS_AUTH, jwks_client=client)
    _all_rejected(verifier, _junk_kid_tokens())
    assert client.fetches == 1
    for _ in range(5):
        verifier.verify(rsa_token())
    assert client.fetches == 1


def test_the_throttle_holds_through_the_middleware() -> None:
    clock = FrozenClock()
    client = CountingJwksClient(jwks=OTHER_JWKS, clock=clock)
    calls: list[str] = []

    class _Stub:
        def list_projects(self, *, limit: int = 50) -> list[Any]:
            calls.append("list_projects")
            return []

    app = create_app(cast(Store, _Stub()), auth=JWKS_AUTH, jwks_client=client)
    http = TestClient(app, base_url="https://api.thebureau.invalid")
    for token in _junk_kid_tokens():
        resp = http.get("/v1/projects", headers={"authorization": f"Bearer {token}"})
        assert resp.status_code == 401
        assert resp.content == UNAUTHORIZED
        assert resp.headers["www-authenticate"] == "Bearer"
    assert calls == []
    assert client.fetches <= 1


def test_with_no_injected_client_the_verifier_builds_a_throttled_one_offline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built: list[ThrottledJwksClient] = []

    def no_network(self: ThrottledJwksClient) -> Any:
        built.append(self)
        raise PyJWKClientConnectionError("offline in tests")

    monkeypatch.setattr(ThrottledJwksClient, "_fetch_jwks", no_network)
    verifier = TokenVerifier(JWKS_AUTH)
    for _ in range(BURST):
        with pytest.raises(PyJWKClientConnectionError):
            verifier.verify(rsa_token())

    # One client, built lazily on the first verify, and the 30 s window held the rest back.
    assert len(built) == 1
    [client] = built
    assert type(client) is ThrottledJwksClient
    assert client.uri == JWKS_AUTH.jwks_url
    assert client.timeout == 5
    assert client.jwk_set_cache is not None
    assert client.jwk_set_cache.lifespan == 300
    # cache_keys=False: pyjwt leaves get_signing_key unwrapped (an lru_cache has cache_info).
    assert not hasattr(client.get_signing_key, "cache_info")
