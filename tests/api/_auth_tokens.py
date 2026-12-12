"""Bearer-token helpers for apps built with an `AuthConfig` (test helper, invented keys only)."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from jwt.algorithms import ECAlgorithm, RSAAlgorithm

from bureau.api.auth import AuthConfig, ThrottledJwksClient

ISSUER = "https://idp-7f3a.thebureau.invalid/"
AUDIENCE = "https://api-7f3a.thebureau.invalid"
HS_SECRET = b"atlas-invented-hs256-secret-7f3a-0123456789"
JWKS_URL = "https://idp-7f3a.thebureau.invalid/.well-known/jwks.json"
RSA_KID = "kid-atlas-7f3a"
EC_KID = "kid-atlas-7f3a-es"

HS_AUTH = AuthConfig(ISSUER, AUDIENCE, hs256_secret=HS_SECRET)
JWKS_AUTH = AuthConfig(ISSUER, AUDIENCE, jwks_url=JWKS_URL)

# Generated once per test session; never written anywhere.
RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
EC_KEY = ec.generate_private_key(ec.SECP256R1())


def _jwk(as_dict: dict[str, Any], kid: str) -> dict[str, Any]:
    return {**as_dict, "kid": kid, "use": "sig"}


JWKS: dict[str, Any] = {
    "keys": [
        _jwk(RSAAlgorithm.to_jwk(RSA_KEY.public_key(), as_dict=True), RSA_KID),
        _jwk(ECAlgorithm.to_jwk(EC_KEY.public_key(), as_dict=True), EC_KID),
    ]
}


def claims(config: AuthConfig = HS_AUTH, **overrides: Any) -> dict[str, Any]:
    """Valid `iss`, `aud` and `exp` (an hour out); a value of `None` drops the claim."""
    payload: dict[str, Any] = {
        "iss": config.issuer,
        "aud": config.audience,
        "exp": int(time.time()) + 3600,
        "sub": "acme-operator",
    }
    payload.update(overrides)
    return {k: v for k, v in payload.items() if v is not None}


def bearer_headers(config: AuthConfig, **overrides: Any) -> dict[str, str]:
    """A valid HS256 token for `config`; `overrides` replace or (with `None`) drop claims."""
    assert config.hs256_secret is not None, "bearer_headers mints HS256 tokens only"
    token = jwt.encode(claims(config, **overrides), config.hs256_secret, algorithm="HS256")
    return {"authorization": f"Bearer {token}"}


def rsa_token(*, kid: str | None = RSA_KID, algorithm: str = "RS256", **overrides: Any) -> str:
    headers = {"kid": kid} if kid is not None else None
    return jwt.encode(claims(JWKS_AUTH, **overrides), RSA_KEY, algorithm=algorithm, headers=headers)


def ec_token(*, kid: str = EC_KID, **overrides: Any) -> str:
    payload = claims(JWKS_AUTH, **overrides)
    return jwt.encode(payload, EC_KEY, algorithm="ES256", headers={"kid": kid})


class CountingJwksClient(ThrottledJwksClient):
    """Serves `jwks` (or raises `error`) from memory and counts every network-leg call."""

    def __init__(
        self,
        *,
        jwks: dict[str, Any] | None = None,
        error: Exception | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(JWKS_URL, clock=clock)
        self.jwks = jwks if jwks is not None else JWKS
        self.error = error
        self.fetches = 0

    def _fetch_jwks(self) -> Any:
        self.fetches += 1
        if self.error is not None:
            raise self.error
        return self.jwks


class FrozenClock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now
