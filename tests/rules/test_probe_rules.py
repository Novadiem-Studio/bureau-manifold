"""Health probe rules (AC-7, unit half; R-5): outcome, target URL, error class normalisation."""

from __future__ import annotations

import re

import pytest

from bureau.exceptions import InvalidRequestError
from bureau.rules.probes import (
    PROBE_DEADLINE_ERROR_CLASS,
    classify_probe,
    probe_error_class,
    validate_probe_url,
)

# The `last_error_class` check in migrations/0004, written out so the test does not trust the rule.
ERROR_CLASS_COLUMN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
ACCEPTED_URL = "https://status.atlas-service.invalid/healthz"


@pytest.mark.parametrize(
    ("expected", "observed", "outcome"),
    [
        (200, 200, "up"),
        (204, 204, "up"),
        (200, 301, "down"),
        (200, 500, "down"),
        (301, 200, "down"),
        (200, None, "error"),
    ],
)
def test_classify_probe(expected: int, observed: int | None, outcome: str) -> None:
    assert classify_probe(expected, observed) == outcome


def test_validate_probe_url_accepts_and_strips() -> None:
    assert validate_probe_url(f"  {ACCEPTED_URL}\n") == ACCEPTED_URL
    assert validate_probe_url("http://atlas-service.invalid") == "http://atlas-service.invalid"
    assert (
        validate_probe_url("https://atlas-service.invalid:8443/healthz?probe=1")
        == "https://atlas-service.invalid:8443/healthz?probe=1"
    )


def _over_limit_url() -> str:
    prefix = "https://status.atlas-service.invalid/"
    url = prefix + "a" * (2001 - len(prefix))
    assert len(url) == 2001
    return url


@pytest.mark.parametrize(
    "url",
    [
        pytest.param("https://u:p@x.invalid/", id="userinfo"),
        pytest.param("https://u@x.invalid", id="user-only"),
        pytest.param("https://status.atlas-service.invalid/healthz#top", id="fragment"),
        pytest.param("ftp://status.atlas-service.invalid/healthz", id="ftp"),
        pytest.param("file:///etc/hostname", id="file"),
        pytest.param("https:///healthz", id="no-host"),
        pytest.param("https://:443/healthz", id="port-only"),
        pytest.param("http://:8080", id="port-only-no-path"),
        pytest.param("https://", id="empty-host"),
        pytest.param("status.atlas-service.invalid/healthz", id="no-scheme"),
        pytest.param("https://status atlas.invalid/", id="space-in-host"),
        pytest.param("", id="blank"),
        pytest.param(_over_limit_url(), id="2001-chars"),
    ],
)
def test_validate_probe_url_refuses_without_echo(url: str) -> None:
    with pytest.raises(InvalidRequestError) as excinfo:
        validate_probe_url(url)
    message = str(excinfo.value)
    assert message
    if url:
        assert url not in message
    assert "invalid" not in message


def test_validate_probe_url_message_is_fixed() -> None:
    messages = set()
    for url in ("https://u:p@x.invalid/", "ftp://x.invalid/", _over_limit_url()):
        with pytest.raises(InvalidRequestError) as excinfo:
            validate_probe_url(url)
        messages.add(str(excinfo.value))
    assert len(messages) == 1


def test_validate_probe_url_accepts_exactly_2000_chars() -> None:
    prefix = "https://status.atlas-service.invalid/"
    url = prefix + "a" * (2000 - len(prefix))
    assert validate_probe_url(url) == url


def test_probe_error_class_keeps_a_plain_class_name() -> None:
    assert probe_error_class("ConnectTimeout") == "ConnectTimeout"
    assert ERROR_CLASS_COLUMN.fullmatch(PROBE_DEADLINE_ERROR_CLASS)


@pytest.mark.parametrize(
    "name",
    [
        pytest.param("E" * 100, id="100-chars"),
        pytest.param("7" * 100, id="digit-leading-100-chars"),
        pytest.param("9Lives", id="digit-leading"),
        pytest.param("ZeitüberschreitungFehler", id="non-ascii"),
        pytest.param("超时", id="all-non-ascii"),
        pytest.param("httpx2.ConnectError", id="dotted"),
        pytest.param("", id="empty"),
    ],
)
def test_probe_error_class_always_fits_the_column(name: str) -> None:
    result = probe_error_class(name)
    assert ERROR_CLASS_COLUMN.fullmatch(result), result


def test_probe_error_class_truncates_to_64() -> None:
    assert probe_error_class("E" * 100) == "E" * 64
    assert probe_error_class("9Lives") == "_9Lives"
    assert probe_error_class("Zeitüberschreitung") == "Zeit_berschreitung"
