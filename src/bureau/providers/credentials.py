"""CredentialProvider seam: where a runtime spawn's model credentials come from (FR-12.2, D-20).

`runtime_env(runtime)` returns the credential env vars for one spawn. It is called inside each
`invoke`, never cached, so a rotated token file is picked up by the next spawn (FR-9).
`HostFileCredentialProvider` is today's behaviour: the Claude subscription token read from a
`0600` regular file opened with `O_NOFOLLOW`. Which keys a provider may return is enforced by the
caller (`build_claude_env`), not trusted from the provider. GitHub App tokens are not modelled:
`GhCliDeliveryTransport` keeps host `gh` auth.
"""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path
from typing import Protocol

from bureau.exceptions import InvalidRequestError
from bureau.models import RuntimeId


class CredentialProvider(Protocol):
    def runtime_env(self, runtime: RuntimeId) -> dict[str, str]: ...


def read_secret_file_0600(path: Path) -> str:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise InvalidRequestError("oauth token path must not be a symlink") from exc
        raise InvalidRequestError("cannot open oauth token file") from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InvalidRequestError("oauth token path must be a regular file")
        if (st.st_mode & 0o777) != 0o600:
            raise InvalidRequestError("oauth token file permissions must be 0600")
        raw = os.read(fd, 16_384)
    finally:
        os.close(fd)

    token = raw.decode("utf-8").strip()
    if not token:
        raise InvalidRequestError("oauth token file is empty")
    return token


class HostFileCredentialProvider:
    """Host subscription token from a `0600` file, re-read on every call."""

    def __init__(self, claude_oauth_token_file: Path | None = None) -> None:
        self._claude_oauth_token_file = claude_oauth_token_file

    def runtime_env(self, runtime: RuntimeId) -> dict[str, str]:
        if runtime != "claude" or self._claude_oauth_token_file is None:
            return {}
        return {"CLAUDE_CODE_OAUTH_TOKEN": read_secret_file_0600(self._claude_oauth_token_file)}
