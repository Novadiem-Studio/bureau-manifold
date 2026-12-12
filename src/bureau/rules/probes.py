"""Pure rules for operator health probes (R-5).

Outcome classification, target URL validation, and the error class normalisation that keeps a
transport exception's class name inside the `last_error_class` column check. No I/O.
"""

from __future__ import annotations

import re

from bureau.exceptions import InvalidRequestError
from bureau.models import ProbeOutcome

MAX_PROBE_URL_LENGTH = 2000
# Scheme, a host part with no userinfo (`@`) that does not start with `:` (a port-only authority
# has no host), then an optional path or query. `#` is refused everywhere, so a fragment never
# reaches the column.
PROBE_URL = re.compile(r"^https?://[^/@\s?#:][^/@\s?#]*(?:[/?][^\s#]*)?$")
INVALID_PROBE_URL_MESSAGE = (
    "target_url must be an http(s) URL with a host, no credentials and no fragment"
)

PROBE_DEADLINE_ERROR_CLASS = "ProbeRunDeadlineExceeded"
MAX_ERROR_CLASS_LENGTH = 64
_NON_IDENTIFIER_CHAR = re.compile(r"[^A-Za-z0-9_]")


def classify_probe(expected_status: int, observed_status: int | None) -> ProbeOutcome:
    if observed_status is None:
        return "error"
    return "up" if observed_status == expected_status else "down"


def validate_probe_url(url: str) -> str:
    """Return the stripped URL or raise with one fixed message that never echoes it."""
    candidate = url.strip()
    if len(candidate) > MAX_PROBE_URL_LENGTH or PROBE_URL.fullmatch(candidate) is None:
        raise InvalidRequestError(INVALID_PROBE_URL_MESSAGE)
    return candidate


def probe_error_class(name: str) -> str:
    """Normalise an exception class name to `^[A-Za-z_][A-Za-z0-9_]{0,63}$`."""
    normalized = _NON_IDENTIFIER_CHAR.sub("_", name)
    if not normalized or normalized[0].isdigit():
        normalized = "_" + normalized
    return normalized[:MAX_ERROR_CLASS_LENGTH]
