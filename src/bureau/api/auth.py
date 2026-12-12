"""Opt-in bearer JWT gate (R-7, R-8, R-9, D-14a, D-14d).

Passing an `AuthConfig` to `create_app` is what turns open mode off (R-12) and installs
`BearerAuthMiddleware`, which refuses every path outside `EXEMPT_PATHS` without a valid token.

Scope types: only `lifespan` passes through untouched. A `websocket` scope is closed with 1008
before the app sees it, and any other non-http type never reaches the app. This deliberately
tightens the spec's "non-http scopes pass through": a websocket route added later must not
skip the gate. Verification runs on its own `AUTH_VERIFY_THREADS` limiter, so a slow JWKS fetch
cannot park the shared default threadpool that sync handlers and the exempt webhook use.

JWKS refetch throttle (D-14d), read against the installed pyjwt 2.15.1 `jwt/jwks_client.py`:
- pyjwt's own `cooldown_duration` (default 30 s) is measured from `_last_successful_fetch`,
  which is set only after a fetch succeeds (lines 127, 187, 290) and checked only on the
  unknown-`kid` refresh (lines 281-290). A failing or cold endpoint never arms it, so each
  junk-`kid` request would fetch again, holding the client lock (line 277) for the timeout.
  `ThrottledJwksClient` therefore spaces fetch ATTEMPTS, failed ones included, at least
  `JWKS_MIN_REFETCH_SECONDS` apart. pyjwt's cooldown stays at its default as a second layer
  that nothing here relies on.
- `cache_keys=False`: the per-key LRU has no time expiry (lines 70-77), so a key rotated out of
  the JWKS would keep validating. The whole-set cache (`lifespan=300`) does expire.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import anyio
import anyio.to_thread
import jwt
from jwt import PyJWKClient, PyJWKClientConnectionError
from starlette.types import ASGIApp, Receive, Scope, Send

from bureau.exceptions import InvalidRequestError

# Fixed: a configured value never travels in an error.
INVALID_AUTH_CONFIG_MESSAGE = "auth configuration is incomplete or invalid"

ENV_AUTH_MODE = "BUREAU_AUTH_MODE"
ENV_AUTH_ISSUER = "BUREAU_AUTH_ISSUER"
ENV_AUTH_AUDIENCE = "BUREAU_AUTH_AUDIENCE"
ENV_JWT_SECRET = "BUREAU_JWT_SECRET"  # noqa: S105 - an env var name, not a secret
ENV_JWKS_URL = "BUREAU_JWKS_URL"
OPEN_MODE = "open"

HS256_SECRET_MIN_BYTES = 32
JWKS_MIN_REFETCH_SECONDS = 30.0
JWKS_CACHE_LIFESPAN_SECONDS = 300
JWKS_FETCH_TIMEOUT_SECONDS = 5
JWT_LEEWAY_SECONDS = 30
TOKEN_MAX_BYTES = 8192
HS_ALGORITHMS = ("HS256",)
JWKS_ALGORITHMS = ("RS256", "ES256")
REQUIRED_CLAIMS = ("exp", "iss", "aud")
# Threads token verification may hold at once. A JWKS fetch can block up to its 5 s timeout;
# with its own limiter, a burst of those waits here instead of in anyio's default pool (40).
AUTH_VERIFY_THREADS = 8
WS_POLICY_VIOLATION = 1008

EXEMPT_PATHS = frozenset({"/v1/health", "/v1/webhooks/inbound"})
# Must stay byte-identical to the 401 the app's BureauError handler emits (prompt 02).
UNAUTHORIZED_BODY = b'{"error":"unauthorized"}'

_log = logging.getLogger("bureau.api.auth")


def _https_url_with_host(value: str) -> bool:
    if not value.startswith("https://"):
        return False
    try:
        return bool(urlsplit(value).hostname)
    except ValueError:
        return False


@dataclass(frozen=True)
class AuthConfig:
    issuer: str
    audience: str
    # repr=False: a logged or printed config never shows the secret.
    hs256_secret: bytes | None = field(default=None, repr=False)
    jwks_url: str | None = None

    def __post_init__(self) -> None:
        # Every check lives here, so direct construction fails closed exactly like from_env.
        # Exactly one key source; none or both fails closed.
        if (self.hs256_secret is None) == (self.jwks_url is None):
            raise InvalidRequestError(INVALID_AUTH_CONFIG_MESSAGE)
        if not self.issuer.strip() or not self.audience.strip():
            raise InvalidRequestError(INVALID_AUTH_CONFIG_MESSAGE)
        if self.hs256_secret is not None and len(self.hs256_secret) < HS256_SECRET_MIN_BYTES:
            raise InvalidRequestError(INVALID_AUTH_CONFIG_MESSAGE)
        if self.jwks_url is not None and not _https_url_with_host(self.jwks_url):
            raise InvalidRequestError(INVALID_AUTH_CONFIG_MESSAGE)

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> AuthConfig | None:
        """`None` means open mode, which only `BUREAU_AUTH_MODE=open` names (D-14a).

        An empty `BUREAU_AUTH_MODE` counts as unset. The four auth variables count as set
        whenever present, empty or not, so `open` beside an empty one still refuses.
        """
        mode = environ.get(ENV_AUTH_MODE, "")
        issuer = environ.get(ENV_AUTH_ISSUER)
        audience = environ.get(ENV_AUTH_AUDIENCE)
        secret = environ.get(ENV_JWT_SECRET)
        jwks_url = environ.get(ENV_JWKS_URL)
        any_auth_var = any(v is not None for v in (issuer, audience, secret, jwks_url))
        if mode == OPEN_MODE and not any_auth_var:
            return None
        if mode != "" or not any_auth_var:
            raise InvalidRequestError(INVALID_AUTH_CONFIG_MESSAGE)
        return cls(
            issuer=issuer if issuer is not None else "",
            audience=audience if audience is not None else "",
            hs256_secret=secret.encode("utf-8") if secret is not None else None,
            jwks_url=jwks_url,
        )


class ThrottledJwksClient(PyJWKClient):
    """`PyJWKClient` whose network fetch attempts are at least `JWKS_MIN_REFETCH_SECONDS` apart."""

    def __init__(self, jwks_url: str, *, clock: Callable[[], float] = time.monotonic) -> None:
        super().__init__(
            jwks_url,
            cache_keys=False,
            cache_jwk_set=True,
            lifespan=JWKS_CACHE_LIFESPAN_SECONDS,
            timeout=JWKS_FETCH_TIMEOUT_SECONDS,
        )
        self._clock = clock
        self._last_attempt: float | None = None
        self._attempt_lock = threading.Lock()

    def fetch_data(self) -> Any:
        with self._attempt_lock:
            now = self._clock()
            if (
                self._last_attempt is not None
                and now - self._last_attempt < JWKS_MIN_REFETCH_SECONDS
            ):
                raise PyJWKClientConnectionError("jwks refetch throttled")
            # Recorded before the network call, so a failed attempt also starts the interval.
            self._last_attempt = now
        return self._fetch_jwks()

    def _fetch_jwks(self) -> Any:
        """The only network leg; tests override it."""
        return super().fetch_data()


class TokenVerifier:
    """Verifies a bearer token against one `AuthConfig`; `verify` raises on any failure.

    Algorithms are pinned per key source, never read from the token header.
    """

    def __init__(self, config: AuthConfig, *, jwks_client: PyJWKClient | None = None) -> None:
        self._config = config
        self._jwks_client = jwks_client
        self._client_lock = threading.Lock()

    def _client(self, jwks_url: str) -> PyJWKClient:
        with self._client_lock:
            if self._jwks_client is None:
                self._jwks_client = ThrottledJwksClient(jwks_url)
            return self._jwks_client

    def verify(self, token: str) -> None:
        config = self._config
        key: Any
        if config.hs256_secret is not None:
            key, algorithms = config.hs256_secret, list(HS_ALGORITHMS)
        elif config.jwks_url is not None:
            # A missing or unknown `kid` goes through the throttled fetch path.
            key = self._client(config.jwks_url).get_signing_key_from_jwt(token).key
            algorithms = list(JWKS_ALGORITHMS)
        else:  # unreachable: AuthConfig requires exactly one key source
            raise InvalidRequestError(INVALID_AUTH_CONFIG_MESSAGE)
        jwt.decode(
            token,
            key,
            algorithms=algorithms,
            audience=config.audience,
            issuer=config.issuer,
            options={"require": list(REQUIRED_CLAIMS)},
            leeway=JWT_LEEWAY_SECONDS,
        )


def _bearer_token(scope: Scope) -> str | None:
    values: list[bytes] = [
        bytes(v) for k, v in scope.get("headers", ()) if bytes(k).lower() == b"authorization"
    ]
    if len(values) != 1:
        return None
    scheme, _, rest = values[0].partition(b" ")
    token = rest.strip()
    if scheme.lower() != b"bearer" or not token or len(token) > TOKEN_MAX_BYTES:
        return None
    if any(c in b" \t" for c in token):
        return None
    try:
        return token.decode("ascii")
    except UnicodeDecodeError:
        return None


async def _unauthorized(send: Send) -> None:
    headers = [
        (b"content-length", str(len(UNAUTHORIZED_BODY)).encode("ascii")),
        (b"content-type", b"application/json"),
        (b"www-authenticate", b"Bearer"),
    ]
    await send({"type": "http.response.start", "status": 401, "headers": headers})
    await send({"type": "http.response.body", "body": UNAUTHORIZED_BODY, "more_body": False})


class BearerAuthMiddleware:
    """Pure ASGI, default-deny: every http path outside `EXEMPT_PATHS` needs a valid token.

    Only `lifespan` passes through; websockets are closed unseen (see the module docstring).
    """

    def __init__(self, app: ASGIApp, verifier: TokenVerifier) -> None:
        self.app = app
        self.verifier = verifier
        # Built outside a loop, anyio returns an adapter that binds on first use.
        self.limiter = anyio.CapacityLimiter(AUTH_VERIFY_THREADS)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = scope["type"]
        if kind == "lifespan":
            await self.app(scope, receive, send)
            return
        if kind == "websocket":
            await send({"type": "websocket.close", "code": WS_POLICY_VIOLATION})
            return
        if kind != "http":
            return
        if scope["path"] in EXEMPT_PATHS:
            await self.app(scope, receive, send)
            return
        token = _bearer_token(scope)
        if token is None:
            await _unauthorized(send)
            return
        try:
            # A JWKS fetch blocks, so verification never runs on the event loop.
            await anyio.to_thread.run_sync(self.verifier.verify, token, limiter=self.limiter)
        except Exception as exc:
            # Class name only: an exception message can carry the kid, issuer or URL.
            _log.info("bearer token refused: %s", type(exc).__name__)
            await _unauthorized(send)
            return
        await self.app(scope, receive, send)
