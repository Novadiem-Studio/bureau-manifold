"""Bearer JWT configuration (R-7, R-9).

Only the `AuthConfig` shape lives here so far. Passing one to `create_app` is what turns open
mode off (R-12).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from bureau.exceptions import InvalidRequestError

# Fixed: a configured value never travels in an error.
INVALID_AUTH_CONFIG_MESSAGE = "auth configuration is incomplete or invalid"


@dataclass(frozen=True)
class AuthConfig:
    issuer: str
    audience: str
    # repr=False: a logged or printed config never shows the secret.
    hs256_secret: bytes | None = field(default=None, repr=False)
    jwks_url: str | None = None

    def __post_init__(self) -> None:
        # Exactly one key source; none or both fails closed.
        if (self.hs256_secret is None) == (self.jwks_url is None):
            raise InvalidRequestError(INVALID_AUTH_CONFIG_MESSAGE)
