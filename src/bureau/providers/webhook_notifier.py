"""Outbound checkpoint cards for a chat bridge (R-4, D-9, D-10, D-11).

When a checkpoint opens and the run has been moved to `awaiting_human` / `paused`, a signed
JSON card goes to one configured URL. The card is a courtesy: delivery is best effort, every
failure is swallowed and logged by exception type only, and nothing about the run's state or
its queue depends on it.

Unconfigured by default: `HttpWebhookNotifier.from_env` returns the null notifier when
`BUREAU_WEBHOOK_OUTBOUND_URL` is unset. No entrypoint calls it yet (D-11).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from typing import Protocol

import httpx2

from bureau.exceptions import InvalidRequestError
from bureau.models import Checkpoint, Run
from bureau.rules.webhooks import (
    SIGNATURE_HEADER,
    WEBHOOK_SECRET_MIN_BYTES,
    checkpoint_card,
    sign_body,
)

ENV_WEBHOOK_SECRET = "BUREAU_WEBHOOK_SECRET"  # noqa: S105 - an env var name, not a secret
ENV_WEBHOOK_OUTBOUND_URL = "BUREAU_WEBHOOK_OUTBOUND_URL"

TIMEOUT_SECONDS = 5.0

_log = logging.getLogger("bureau.providers.webhook_notifier")


def webhook_secret_from_env(environ: Mapping[str, str]) -> bytes | None:
    """The shared HMAC key, or `None` when unset or empty. A short key is refused, never used."""
    raw = environ.get(ENV_WEBHOOK_SECRET, "")
    if not raw:
        return None
    secret = raw.encode("utf-8")
    if len(secret) < WEBHOOK_SECRET_MIN_BYTES:
        # Fixed message: the value never travels in an error.
        raise InvalidRequestError("webhook secret is too short")
    return secret


class WebhookNotifier(Protocol):
    def checkpoint_opened(self, run: Run, checkpoint: Checkpoint) -> None: ...


class NullWebhookNotifier:
    """The default: no chat bridge configured. Every call is a no-op."""

    def checkpoint_opened(self, run: Run, checkpoint: Checkpoint) -> None:
        _ = (run, checkpoint)


# shortcut: best-effort, no retry; add an outbox if cards go missing
class HttpWebhookNotifier:
    """POSTs one signed card per opened checkpoint."""

    def __init__(
        self,
        url: str,
        secret: bytes,
        *,
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        self._url = url
        self._secret = secret
        self._transport = transport

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> WebhookNotifier:
        url = environ.get(ENV_WEBHOOK_OUTBOUND_URL, "").strip()
        if not url:
            return NullWebhookNotifier()
        if not url.startswith("https://"):
            raise InvalidRequestError("webhook outbound URL must use https")
        secret = webhook_secret_from_env(environ)
        if secret is None:
            raise InvalidRequestError("webhook outbound URL needs a webhook secret")
        return cls(url, secret)

    def checkpoint_opened(self, run: Run, checkpoint: Checkpoint) -> None:
        # Catch `Exception`: a timeout, a refused connection, a bad card and a non-2xx answer
        # (redirects are not followed, so a 3xx counts too) must all leave the caller's state
        # write standing. The warning names the exception type only, never its message, which
        # can carry the URL or the remote's text.
        try:
            body = json.dumps(
                checkpoint_card(run.slug, checkpoint), separators=(",", ":")
            ).encode("utf-8")
            headers = {
                "content-type": "application/json",
                SIGNATURE_HEADER: sign_body(self._secret, "outbound", body),
            }
            # Streamed and closed unread: the answer body is untrusted and unbounded, and only
            # the status matters.
            with (
                httpx2.Client(
                    timeout=TIMEOUT_SECONDS,
                    follow_redirects=False,
                    trust_env=False,
                    transport=self._transport,
                ) as client,
                client.stream("POST", self._url, content=body, headers=headers) as response,
            ):
                if not response.is_success:
                    raise httpx2.HTTPStatusError(
                        "card refused", request=response.request, response=response
                    )
        except Exception as exc:
            _log.warning("checkpoint card not delivered: %s", type(exc).__name__)
