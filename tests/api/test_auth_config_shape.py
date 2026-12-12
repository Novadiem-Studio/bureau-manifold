"""`AuthConfig` fails closed unless it has exactly one key source (C2b shape; prompt 06 adds env).

The secret and URL are invented; the refusal message is fixed and echoes none of them.
"""

from __future__ import annotations

import pytest

from bureau.api.auth import AuthConfig
from bureau.exceptions import InvalidRequestError

ISSUER = "https://issuer.thebureau.invalid"
AUDIENCE = "bureau-manifold-tests-aud"
SECRET = b"atlas-test-secret-0123456789-abcdefgh"
JWKS_URL = "https://jwks.thebureau.invalid/keys"


@pytest.mark.parametrize(
    ("hs256_secret", "jwks_url"),
    [
        pytest.param(None, None, id="no-key-source"),
        pytest.param(SECRET, JWKS_URL, id="both-key-sources"),
    ],
)
def test_auth_config_without_exactly_one_key_source_is_refused(
    hs256_secret: bytes | None, jwks_url: str | None
) -> None:
    with pytest.raises(InvalidRequestError) as caught:
        AuthConfig(ISSUER, AUDIENCE, hs256_secret=hs256_secret, jwks_url=jwks_url)
    message = str(caught.value)
    assert message == "auth configuration is incomplete or invalid"
    for value in (ISSUER, AUDIENCE, SECRET.decode(), JWKS_URL):
        assert value not in message


def test_auth_config_with_no_key_source_argument_is_refused() -> None:
    with pytest.raises(InvalidRequestError):
        AuthConfig(ISSUER, AUDIENCE)


def test_hs256_only_auth_config_is_accepted_and_hides_the_secret() -> None:
    config = AuthConfig(ISSUER, AUDIENCE, hs256_secret=SECRET)
    assert (config.issuer, config.audience, config.hs256_secret, config.jwks_url) == (
        ISSUER,
        AUDIENCE,
        SECRET,
        None,
    )
    assert SECRET.decode() not in repr(config)
    assert repr(SECRET) not in repr(config)


def test_jwks_only_auth_config_is_accepted() -> None:
    config = AuthConfig(ISSUER, AUDIENCE, jwks_url=JWKS_URL)
    assert (config.hs256_secret, config.jwks_url) == (None, JWKS_URL)
