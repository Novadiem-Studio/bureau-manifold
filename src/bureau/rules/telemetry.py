"""Pure parsers for cgroup v2 telemetry files (R-6). Unreadable or unbounded values are `None`."""

from __future__ import annotations

import re

_UNSIGNED = re.compile(r"[0-9]+")


def _unsigned(token: str) -> int | None:
    # ASCII digits only: bare int() would also take "+5", "1_000" and non-ASCII digits.
    return int(token) if _UNSIGNED.fullmatch(token) else None


def parse_cgroup_memory(text: str) -> int | None:
    """`memory.max` / `memory.current`: bytes, or `None` for `max` and anything unparseable."""
    return _unsigned(text.strip())


def parse_cgroup_cpu_max(text: str) -> float | None:
    """`cpu.max` (`"<quota> <period>"`): cores as quota / period, `None` when unbounded or bad."""
    parts = text.split()
    if len(parts) != 2:
        return None
    quota, period = _unsigned(parts[0]), _unsigned(parts[1])
    if quota is None or period is None or period == 0:
        return None
    return quota / period
