"""`AuthConfig` from the environment and by direct construction (AC-10 auth cases, D-14a).

Open mode is named, never inferred: only `BUREAU_AUTH_MODE=open` with none of the four auth
variables gives `None`. Every refusal raises the one fixed message, which carries no configured
value. Direct construction applies the same checks, so a caller that skips `from_env` cannot
build a weaker config. All values are invented.
"""

from __future__ import annotations

import pytest

from bureau.api.auth import AuthConfig
from bureau.exceptions import InvalidRequestError

MESSAGE = "auth configuration is incomplete or invalid"
ISSUER = "https://idp-7f3a.thebureau.invalid/"
AUDIENCE = "https://api-7f3a.thebureau.invalid"
SECRET = "atlas-invented-hs256-secret-7f3a-0123456789"  # 43 bytes
SECRET_31 = "s" * 31
SECRET_32 = "s" * 32
JWKS_URL = "https://idp-7f3a.thebureau.invalid/.well-known/jwks.json"
HTTP_JWKS_URL = "http://idp-7f3a.thebureau.invalid/.well-known/jwks.json"
CONFIGURED_VALUES = (ISSUER, AUDIENCE, SECRET, SECRET_31, JWKS_URL, HTTP_JWKS_URL, "jwt", "OPEN")

HS = {
    "BUREAU_AUTH_ISSUER": ISSUER,
    "BUREAU_AUTH_AUDIENCE": AUDIENCE,
    "BUREAU_JWT_SECRET": SECRET,
}
JWKS = {
    "BUREAU_AUTH_ISSUER": ISSUER,
    "BUREAU_AUTH_AUDIENCE": AUDIENCE,
    "BUREAU_JWKS_URL": JWKS_URL,
}


def _assert_fixed(caught: pytest.ExceptionInfo[InvalidRequestError]) -> None:
    message = str(caught.value)
    assert message == MESSAGE
    for value in CONFIGURED_VALUES:
        assert value not in message


def test_hs256_environment_builds_a_config() -> None:
    config = AuthConfig.from_env(HS)
    assert config == AuthConfig(ISSUER, AUDIENCE, hs256_secret=SECRET.encode())


def test_jwks_environment_builds_a_config() -> None:
    config = AuthConfig.from_env(JWKS)
    assert config == AuthConfig(ISSUER, AUDIENCE, jwks_url=JWKS_URL)


def test_empty_auth_mode_counts_as_unset() -> None:
    assert AuthConfig.from_env({**HS, "BUREAU_AUTH_MODE": ""}) == AuthConfig.from_env(HS)


def test_secret_of_exactly_32_bytes_is_accepted() -> None:
    config = AuthConfig.from_env({**HS, "BUREAU_JWT_SECRET": SECRET_32})
    assert config is not None
    assert config.hs256_secret == SECRET_32.encode()


def test_open_mode_by_name_with_no_auth_variable_is_none() -> None:
    assert AuthConfig.from_env({"BUREAU_AUTH_MODE": "open"}) is None


def test_open_mode_ignores_unrelated_variables() -> None:
    assert AuthConfig.from_env({"BUREAU_AUTH_MODE": "open", "PATH": "/usr/bin"}) is None


@pytest.mark.parametrize(
    "environ",
    [
        pytest.param({}, id="nothing-set"),
        pytest.param({"BUREAU_AUTH_MODE": ""}, id="empty-mode-only"),
        pytest.param({"BUREAU_AUTH_MODE": "open", **HS}, id="open-plus-hs256"),
        pytest.param({"BUREAU_AUTH_MODE": "open", **JWKS}, id="open-plus-jwks"),
        pytest.param({"BUREAU_AUTH_MODE": "open", "BUREAU_AUTH_ISSUER": ISSUER}, id="open-issuer"),
        pytest.param({"BUREAU_AUTH_MODE": "open", "BUREAU_JWT_SECRET": SECRET}, id="open-secret"),
        pytest.param({"BUREAU_AUTH_MODE": "open", "BUREAU_JWT_SECRET": ""}, id="open-empty-var"),
        pytest.param({"BUREAU_AUTH_MODE": "jwt", **HS}, id="mode-jwt"),
        pytest.param({"BUREAU_AUTH_MODE": "OPEN"}, id="mode-upper-open"),
        pytest.param({"BUREAU_AUTH_ISSUER": ISSUER}, id="issuer-without-audience"),
        pytest.param({"BUREAU_AUTH_AUDIENCE": AUDIENCE}, id="audience-without-issuer"),
        pytest.param(
            {"BUREAU_AUTH_ISSUER": ISSUER, "BUREAU_AUTH_AUDIENCE": AUDIENCE}, id="no-key-source"
        ),
        pytest.param({**HS, "BUREAU_JWKS_URL": JWKS_URL}, id="both-key-sources"),
        pytest.param({**HS, "BUREAU_JWT_SECRET": SECRET_31}, id="secret-31-bytes"),
        pytest.param({**HS, "BUREAU_JWT_SECRET": ""}, id="secret-empty"),
        pytest.param({**JWKS, "BUREAU_JWKS_URL": HTTP_JWKS_URL}, id="jwks-http"),
        pytest.param({"BUREAU_JWT_SECRET": SECRET}, id="secret-without-issuer-audience"),
        pytest.param({"BUREAU_JWKS_URL": JWKS_URL}, id="jwks-without-issuer-audience"),
        pytest.param({**HS, "BUREAU_AUTH_ISSUER": ""}, id="empty-issuer"),
    ],
)
def test_every_other_environment_is_refused_with_the_fixed_message(
    environ: dict[str, str],
) -> None:
    with pytest.raises(InvalidRequestError) as caught:
        AuthConfig.from_env(environ)
    _assert_fixed(caught)


@pytest.mark.parametrize(
    ("issuer", "audience", "secret", "jwks_url"),
    [
        pytest.param(ISSUER, AUDIENCE, SECRET_31.encode(), None, id="secret-31-bytes"),
        pytest.param(ISSUER, AUDIENCE, b"", None, id="secret-empty"),
        pytest.param(ISSUER, AUDIENCE, None, HTTP_JWKS_URL, id="jwks-http"),
        pytest.param(ISSUER, AUDIENCE, None, "HTTPS://idp.thebureau.invalid/k", id="jwks-upper"),
        pytest.param(ISSUER, AUDIENCE, None, "https://", id="jwks-no-host"),
        pytest.param(ISSUER, AUDIENCE, None, "https:///keys", id="jwks-empty-host"),
        pytest.param(ISSUER, AUDIENCE, None, "https://[::1/keys", id="jwks-unparseable"),
        pytest.param(ISSUER, AUDIENCE, None, "idp.thebureau.invalid/k", id="jwks-no-scheme"),
        pytest.param("", AUDIENCE, SECRET.encode(), None, id="issuer-empty"),
        pytest.param("   ", AUDIENCE, SECRET.encode(), None, id="issuer-blank"),
        pytest.param(ISSUER, "", SECRET.encode(), None, id="audience-empty"),
        pytest.param(ISSUER, "\t ", None, JWKS_URL, id="audience-blank"),
    ],
)
def test_direct_construction_fails_closed(
    issuer: str, audience: str, secret: bytes | None, jwks_url: str | None
) -> None:
    with pytest.raises(InvalidRequestError) as caught:
        AuthConfig(issuer, audience, hs256_secret=secret, jwks_url=jwks_url)
    _assert_fixed(caught)


def test_direct_construction_accepts_a_32_byte_secret_and_an_https_url() -> None:
    assert AuthConfig(ISSUER, AUDIENCE, hs256_secret=SECRET_32.encode()).hs256_secret is not None
    assert AuthConfig(ISSUER, AUDIENCE, jwks_url=JWKS_URL).jwks_url == JWKS_URL


def test_repr_of_a_complete_hs256_config_hides_the_secret() -> None:
    config = AuthConfig.from_env(HS)
    assert config is not None
    shown = repr(config)
    assert SECRET not in shown
    assert repr(SECRET.encode()) not in shown
    assert ISSUER in shown  # the repr is still a useful repr
