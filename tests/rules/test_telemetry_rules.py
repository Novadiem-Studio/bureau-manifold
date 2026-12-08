"""cgroup v2 parsers (AC-8, unit half; R-6): unbounded or unparseable values are `None`."""

from __future__ import annotations

import pytest

from bureau.rules.telemetry import parse_cgroup_cpu_max, parse_cgroup_memory


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("max\n", None),
        ("1048576\n", 1048576),
        ("0\n", 0),
        ("", None),
        ("garbage\n", None),
        ("-1\n", None),
        ("+5\n", None),
        ("1_000\n", None),
        ("١٢٣\n", None),
        ("12 34\n", None),
    ],
)
def test_parse_cgroup_memory(text: str, expected: int | None) -> None:
    assert parse_cgroup_memory(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("max 100000", None),
        ("max 100000\n", None),
        ("200000 100000", 2.0),
        ("50000 100000\n", 0.5),
        ("200000 0", None),
        ("200000", None),
        ("", None),
        ("garbage", None),
        ("200000 100000 7", None),
        ("-200000 100000", None),
        ("200000 abc", None),
    ],
)
def test_parse_cgroup_cpu_max(text: str, expected: float | None) -> None:
    assert parse_cgroup_cpu_max(text) == expected
