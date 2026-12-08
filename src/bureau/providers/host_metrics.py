"""Host load and cgroup v2 limits for `GET /v1/ops/telemetry` (R-6).

Every value is best effort: a platform without load averages, or a host without cgroup v2 files
(macOS, cgroup v1), reports `None` for that field instead of failing the request.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from bureau.models import HostMetrics
from bureau.rules.telemetry import parse_cgroup_cpu_max, parse_cgroup_memory

DEFAULT_CGROUP_ROOT = Path("/sys/fs/cgroup")


def _read_cgroup_file[T](path: Path, parse: Callable[[str], T | None]) -> T | None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return parse(text)


def read_host_metrics(cgroup_root: Path = DEFAULT_CGROUP_ROOT) -> HostMetrics:
    load: tuple[float | None, float | None, float | None]
    try:
        load = os.getloadavg()
    except OSError:
        load = (None, None, None)
    return HostMetrics(
        load_avg_1m=load[0],
        load_avg_5m=load[1],
        load_avg_15m=load[2],
        cpu_count=os.cpu_count(),
        cgroup_memory_current_bytes=_read_cgroup_file(
            cgroup_root / "memory.current", parse_cgroup_memory
        ),
        cgroup_memory_max_bytes=_read_cgroup_file(cgroup_root / "memory.max", parse_cgroup_memory),
        cgroup_cpu_quota_cores=_read_cgroup_file(cgroup_root / "cpu.max", parse_cgroup_cpu_max),
    )
