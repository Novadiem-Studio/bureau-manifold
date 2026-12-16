"""The one live test: checks a real finished run against the first-live-run criteria.

Deselected by default (`addopts` in pyproject.toml adds `-m "not live"`), so a plain
`uv run pytest` and CI collect it but never select it. Any explicit `-m` on the command line
replaces that addopts filter; the test then fails loudly without its environment, making no
connection. Run it on purpose with `uv run pytest -m live`
after a live job, with BUREAU_LIVE_RUN_SLUG and BUREAU_DATABASE_URL set. Missing either
is a failure, not a skip: someone selected this test, so a silent skip would read as a pass.
"""

from __future__ import annotations

import os

import pytest

from ops.first_live_check import main

MISSING_ENV_MESSAGE = "live test needs BUREAU_LIVE_RUN_SLUG and BUREAU_DATABASE_URL set"


@pytest.mark.live
def test_first_live_check_passes_for_the_named_run() -> None:
    slug = os.environ.get("BUREAU_LIVE_RUN_SLUG", "").strip()
    dsn = os.environ.get("BUREAU_DATABASE_URL", "").strip()
    if not slug or not dsn:
        pytest.fail(MISSING_ENV_MESSAGE, pytrace=False)

    assert main(["--run-slug", slug], environ=os.environ) == 0
