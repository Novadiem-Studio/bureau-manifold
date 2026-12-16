"""Mint a short-lived HS256 bearer for local operator use (R-5, D-5).

    TOKEN=$(.venv/bin/python -m ops.dev_token)

Reads the same auth variables as `bureau.api.main` through its `load_auth`, so a token minted
here is one the served app accepts. Prints the token and nothing else. Refuses with a fixed line
on stderr, exit 2, when the auth configuration is missing, invalid or open, or uses JWKS (no
private key exists locally). No path prints the secret, issuer, audience or JWKS URL.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Callable, Mapping

import jwt

from bureau.api.main import AUTH_REFUSED_MESSAGE, load_auth

TOKEN_TTL_SECONDS = 900
DEV_SUBJECT = "dev-operator"
JWKS_REFUSED_MESSAGE = (
    "Refused: dev_token mints HS256 bearers only; the configured auth uses JWKS."
)


def main(
    argv: list[str] | None = None,
    environ: Mapping[str, str] | None = None,
    *,
    now: Callable[[], float] = time.time,
) -> int:
    parser = argparse.ArgumentParser(
        description="Print a 15-minute HS256 bearer for the configured Manifold API."
    )
    parser.parse_args(argv)

    env: Mapping[str, str] = environ if environ is not None else os.environ
    try:
        auth = load_auth(env)
    except Exception:
        # Fail closed on any error; the message is fixed so no configured value is echoed.
        print(AUTH_REFUSED_MESSAGE, file=sys.stderr)
        return 2
    if auth.jwks_url is not None or auth.hs256_secret is None:
        print(JWKS_REFUSED_MESSAGE, file=sys.stderr)
        return 2

    issued_at = int(now())
    claims = {
        "iss": auth.issuer,
        "aud": auth.audience,
        "sub": DEV_SUBJECT,
        "iat": issued_at,
        "exp": issued_at + TOKEN_TTL_SECONDS,
    }
    print(jwt.encode(claims, auth.hs256_secret, algorithm="HS256"))
    return 0


if __name__ == "__main__":
    sys.exit(main(environ=os.environ))
