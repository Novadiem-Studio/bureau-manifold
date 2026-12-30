"""The Conductor's share of a run's tokens (campaign AC-11, run-local D-11). Pure."""

from __future__ import annotations

from typing import Final

from bureau.models import RunTokenTotals

CONDUCTOR_ROLE: Final = "conductor"
CONDUCTOR_SHARE_LIMIT: Final = 0.10
CONDUCTOR_SHARE_TARGET: Final = 0.05


def conductor_share(totals: RunTokenTotals) -> float | None:
    """Conductor tokens over all tokens of the run; `None` when the run has no tokens."""
    if totals.total_tokens == 0:
        return None
    return totals.conductor_tokens / totals.total_tokens
