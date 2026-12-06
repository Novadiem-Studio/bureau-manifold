"""Deterministic risk-surface classifier for changed paths and unified diffs (S1..S5)."""

from __future__ import annotations

import re
from collections.abc import Sequence

from bureau.models import SurfaceCode

_S1_PATH_RE = re.compile(
    r"(^|/)(migrations?|schema|alembic|prisma|db)(/|\.|$)", re.IGNORECASE | re.MULTILINE
)
_S1_DIFF_RE = re.compile(
    r"^\+.*\b(alter\s+table|drop\s+table|create\s+table|delete\s+from|truncate\s+table)\b",
    re.IGNORECASE | re.MULTILINE,
)

_S2_PATH_RE = re.compile(
    r"(^|/)(billing|payments?|stripe|invoices?|ledger|wallet|orders?)(/|\.|$)",
    re.IGNORECASE | re.MULTILINE,
)
_S2_DIFF_RE = re.compile(
    r"^\+.*\b(stripe|payment_intent|charge|refund|invoice|decimal\.Decimal)\b",
    re.IGNORECASE | re.MULTILINE,
)

_S3_PATH_RE = re.compile(
    r"(^|/)(auth|oauth|jwt|permissions?|rbac|acl|session|security|crypto)(/|\.|$)",
    re.IGNORECASE | re.MULTILINE,
)
_S3_DIFF_RE = re.compile(
    r"^\+.*\b(jwt\.decode|verify_signature|row_level_security|authorization|bearer)\b",
    re.IGNORECASE | re.MULTILINE,
)

_S4_PATH_RE = re.compile(
    r"(^|/)(\.github/workflows|deploy|terraform|pulumi|docker|systemd|webhook)(/|\.|$)",
    re.IGNORECASE | re.MULTILINE,
)
_S4_DIFF_RE = re.compile(
    r"^\+.*\b(gh\s+pr\s+merge|kubectl\s+apply|terraform\s+apply|send_email)\b",
    re.IGNORECASE | re.MULTILINE,
)

_S5_PATH_RE = re.compile(
    r"(^|/)(worker|queue|leases?|locks?|concurrency|scheduler)(/|\.|$)",
    re.IGNORECASE | re.MULTILINE,
)
_S5_DIFF_RE = re.compile(
    r"^\+.*\b(skip\s+locked|pg_advisory_lock|asyncio\.Lock|threading\.Lock|Semaphore)\b",
    re.IGNORECASE | re.MULTILINE,
)


def classify_risk_surfaces(
    changed_paths: Sequence[str],
    diff_text: str = "",
) -> tuple[SurfaceCode, ...]:
    """Classify touched risk surfaces S1..S5 deterministically from paths + added diff lines."""
    surfaces: set[SurfaceCode] = set()
    joined_paths = "\n".join(changed_paths)

    if _S1_PATH_RE.search(joined_paths) or _S1_DIFF_RE.search(diff_text):
        surfaces.add("S1")
    if _S2_PATH_RE.search(joined_paths) or _S2_DIFF_RE.search(diff_text):
        surfaces.add("S2")
    if _S3_PATH_RE.search(joined_paths) or _S3_DIFF_RE.search(diff_text):
        surfaces.add("S3")
    if _S4_PATH_RE.search(joined_paths) or _S4_DIFF_RE.search(diff_text):
        surfaces.add("S4")
    if _S5_PATH_RE.search(joined_paths) or _S5_DIFF_RE.search(diff_text):
        surfaces.add("S5")

    return tuple(sorted(surfaces))
