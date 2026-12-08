"""Webhook signing seam (AC-4; R-1): per-direction HMAC, strict header shape, never raises."""

from __future__ import annotations

import hashlib
import hmac

import pytest

from bureau.rules.webhooks import (
    SIGNATURE_PREFIX,
    WebhookDirection,
    sign_body,
    signature_matches,
)

SECRET = b"atlas-invented-webhook-secret-0123456789"
OTHER_SECRET = b"atlas-invented-webhook-secret-9876543210"
BODY = b'{"action":"run_message","delivery_key":"dlv-atlas-0001"}'
DIRECTIONS: tuple[WebhookDirection, ...] = ("inbound", "outbound")


@pytest.mark.parametrize("direction", DIRECTIONS)
def test_round_trip_per_direction(direction: WebhookDirection) -> None:
    header = sign_body(SECRET, direction, BODY)
    assert header.startswith(SIGNATURE_PREFIX)
    assert len(header) == len(SIGNATURE_PREFIX) + 64
    assert signature_matches(SECRET, direction, BODY, header) is True


@pytest.mark.parametrize(
    ("direction", "label"),
    [("inbound", b"bureau-webhook-inbound-v1"), ("outbound", b"bureau-webhook-outbound-v1")],
)
def test_wire_format_is_label_newline_body(direction: WebhookDirection, label: bytes) -> None:
    # The wire contract a third-party sender implements, spelled out independently.
    expected = hmac.new(SECRET, label + b"\n" + BODY, hashlib.sha256).hexdigest()
    assert sign_body(SECRET, direction, BODY) == "sha256=" + expected


def _digest(direction: WebhookDirection = "inbound") -> str:
    return sign_body(SECRET, direction, BODY)[len(SIGNATURE_PREFIX) :]


@pytest.mark.parametrize(
    "header",
    [
        pytest.param(None, id="missing"),
        pytest.param("", id="empty"),
        pytest.param(_digest(), id="no-prefix"),
        pytest.param("sha1=" + _digest(), id="other-prefix"),
        pytest.param("SHA256=" + _digest(), id="uppercase-prefix"),
        pytest.param(SIGNATURE_PREFIX + "z" * 64, id="non-hex"),
        pytest.param(SIGNATURE_PREFIX + _digest().upper(), id="uppercase-hex"),
        pytest.param(SIGNATURE_PREFIX + _digest()[:-1], id="too-short"),
        pytest.param(SIGNATURE_PREFIX + _digest() + "0", id="too-long"),
        pytest.param(SIGNATURE_PREFIX + _digest() + "\n", id="trailing-newline"),
        pytest.param(" " + SIGNATURE_PREFIX + _digest(), id="leading-space"),
        pytest.param(SIGNATURE_PREFIX + "é" * 64, id="non-ascii"),
        pytest.param(SIGNATURE_PREFIX, id="prefix-only"),
    ],
)
def test_malformed_header_is_refused_without_raising(header: str | None) -> None:
    assert signature_matches(SECRET, "inbound", BODY, header) is False


def test_one_byte_tamper_fails() -> None:
    header = sign_body(SECRET, "inbound", BODY)
    tampered = BODY[:-2] + b"2" + BODY[-1:]
    assert tampered != BODY and len(tampered) == len(BODY)
    assert signature_matches(SECRET, "inbound", tampered, header) is False


def test_other_secret_fails() -> None:
    header = sign_body(OTHER_SECRET, "inbound", BODY)
    assert signature_matches(SECRET, "inbound", BODY, header) is False


@pytest.mark.parametrize(
    ("signed_as", "checked_as"), [("inbound", "outbound"), ("outbound", "inbound")]
)
def test_cross_direction_fails(signed_as: WebhookDirection, checked_as: WebhookDirection) -> None:
    header = sign_body(SECRET, signed_as, BODY)
    assert signature_matches(SECRET, checked_as, BODY, header) is False
