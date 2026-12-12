"""Webhook body signing (HMAC-SHA256 with a per-direction label).

The label is part of the signed bytes, so a body signed for one direction never verifies for
the other: an outbound card the Bureau sent cannot be replayed back at the inbound route.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from typing import Literal

from bureau.models import Checkpoint

SIGNATURE_HEADER = "x-bureau-signature"
SIGNATURE_PREFIX = "sha256="
# One floor for every reader of the webhook secret (`create_app` and the env reader): a short
# (or empty) HMAC key is refused, never used.
WEBHOOK_SECRET_MIN_BYTES = 32

WebhookDirection = Literal["inbound", "outbound"]

INBOUND_LABEL = b"bureau-webhook-inbound-v1"
OUTBOUND_LABEL = b"bureau-webhook-outbound-v1"

_LABELS: dict[str, bytes] = {"inbound": INBOUND_LABEL, "outbound": OUTBOUND_LABEL}
_DIGEST_RE = re.compile(r"[0-9a-f]{64}")


def sign_body(secret: bytes, direction: WebhookDirection, body: bytes) -> str:
    digest = hmac.new(secret, _LABELS[direction] + b"\n" + body, hashlib.sha256).hexdigest()
    return SIGNATURE_PREFIX + digest


def signature_matches(
    secret: bytes, direction: WebhookDirection, body: bytes, header: str | None
) -> bool:
    """True only for `sha256=` plus exactly 64 lowercase hex chars that match. Never raises."""
    if header is None or not header.startswith(SIGNATURE_PREFIX):
        return False
    # fullmatch, not match: `$` would let a trailing newline through. The check also keeps
    # non-ASCII text away from `compare_digest`, which raises TypeError on it.
    if _DIGEST_RE.fullmatch(header[len(SIGNATURE_PREFIX) :]) is None:
        return False
    return hmac.compare_digest(sign_body(secret, direction, body), header)


def checkpoint_card(run_slug: str, checkpoint: Checkpoint) -> dict[str, object]:
    """The outbound card for a newly opened checkpoint: exactly these six keys."""
    return {
        "event": "checkpoint_opened",
        "run_slug": run_slug,
        "checkpoint_id": checkpoint.id,
        "kind": checkpoint.kind,
        "question": checkpoint.question,
        "options": [{"key": o.option_key, "label": o.label} for o in checkpoint.options],
    }
