"""Outbound checkpoint cards (R-4, D-9, D-10) and the webhook env half of AC-10.

Every case runs against an `httpx2.MockTransport`; nothing leaves the process.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from datetime import UTC, datetime

import httpx2
import pytest

from bureau.exceptions import InvalidRequestError
from bureau.models import Checkpoint, CheckpointOption, Run
from bureau.providers.webhook_notifier import (
    ENV_WEBHOOK_OUTBOUND_URL,
    ENV_WEBHOOK_SECRET,
    HttpWebhookNotifier,
    NullWebhookNotifier,
    webhook_secret_from_env,
)
from bureau.rules.webhooks import SIGNATURE_HEADER, signature_matches

URL = "https://chat.thebureau.invalid/hooks"
SECRET = b"atlas-invented-webhook-secret-0123456789"
NOW = datetime(2026, 12, 7, tzinfo=UTC)
LOGGER = "bureau.providers.webhook_notifier"


def _run() -> Run:
    return Run(
        id=7,
        slug="20261207-atlas-cards",
        project_id=1,
        project_slug="atlas-service",
        campaign_id=None,
        title="Usage export",
        workflow="build-review-cold",
        status="awaiting_human",
        phase="awaiting_merge_approval",
        runtime="claude",
        full_tilt=False,
        worktree_path=None,
        branch=None,
        base_sha=None,
        head_sha=None,
        issue_number=None,
        pr_number=None,
        created_at=NOW,
        updated_at=NOW,
        closed_at=None,
    )


def _checkpoint() -> Checkpoint:
    return Checkpoint(
        id=11,
        run_id=7,
        seq_no=1,
        kind="external_action",
        status="open",
        artifact_version_id=None,
        question="Approve merge commit (--merge) for PR #1?",
        options=(
            CheckpointOption(1, "approve", "Approve and merge commit (--merge)"),
            CheckpointOption(2, "hold", "Hold PR open without merging"),
        ),
        signals=(),
        decision_text=None,
        decided_source=None,
        raised_at=NOW,
        resolved_at=None,
    )


class _Capture:
    def __init__(self, status_code: int = 200) -> None:
        self.status_code = status_code
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        request.read()
        self.requests.append(request)
        return httpx2.Response(self.status_code)


def test_card_is_one_signed_post_of_exactly_the_six_keys() -> None:
    capture = _Capture()
    notifier = HttpWebhookNotifier(URL, SECRET, transport=httpx2.MockTransport(capture))
    notifier.checkpoint_opened(_run(), _checkpoint())

    [request] = capture.requests
    assert request.method == "POST"
    assert str(request.url) == URL
    assert request.headers["content-type"] == "application/json"
    body = request.content
    header = request.headers[SIGNATURE_HEADER]
    assert signature_matches(SECRET, "outbound", body, header)
    assert not signature_matches(SECRET, "inbound", body, header)

    card = json.loads(body)
    assert list(card) == ["event", "run_slug", "checkpoint_id", "kind", "question", "options"]
    assert card == {
        "event": "checkpoint_opened",
        "run_slug": "20261207-atlas-cards",
        "checkpoint_id": 11,
        "kind": "external_action",
        "question": "Approve merge commit (--merge) for PR #1?",
        "options": [
            {"key": "approve", "label": "Approve and merge commit (--merge)"},
            {"key": "hold", "label": "Hold PR open without merging"},
        ],
    }


def _raising(request: httpx2.Request) -> httpx2.Response:
    raise httpx2.ConnectError(f"refused by {URL}", request=request)


@pytest.mark.parametrize(
    ("transport", "error_type"),
    [
        pytest.param(httpx2.MockTransport(_raising), "ConnectError", id="transport-raises"),
        pytest.param(httpx2.MockTransport(_Capture(500)), "HTTPStatusError", id="answer-500"),
        pytest.param(httpx2.MockTransport(_Capture(302)), "HTTPStatusError", id="answer-302"),
    ],
)
def test_a_failed_delivery_returns_normally_and_logs_only_the_type(
    transport: httpx2.MockTransport, error_type: str, caplog: pytest.LogCaptureFixture
) -> None:
    notifier = HttpWebhookNotifier(URL, SECRET, transport=transport)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        notifier.checkpoint_opened(_run(), _checkpoint())  # returns: nothing escaped
    [record] = [r for r in caplog.records if r.name == LOGGER]
    assert record.getMessage() == f"checkpoint card not delivered: {error_type}"
    assert "thebureau.invalid" not in caplog.text
    assert SECRET.decode() not in caplog.text


class _UnreadableBody(httpx2.SyncByteStream):
    """An answer body that must never be read: iterating it records the read and raises."""

    def __init__(self) -> None:
        self.read_attempts = 0
        self.closed = False

    def __iter__(self) -> Iterator[bytes]:
        self.read_attempts += 1
        raise AssertionError("the answer body was read")

    def close(self) -> None:
        self.closed = True


@pytest.mark.parametrize(
    ("status_code", "logged"),
    [
        pytest.param(200, [], id="answer-200"),
        pytest.param(500, ["checkpoint card not delivered: HTTPStatusError"], id="answer-500"),
    ],
)
def test_the_answer_body_is_closed_unread(
    status_code: int, logged: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    answer = _UnreadableBody()
    transport = httpx2.MockTransport(lambda _req: httpx2.Response(status_code, stream=answer))
    notifier = HttpWebhookNotifier(URL, SECRET, transport=transport)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        notifier.checkpoint_opened(_run(), _checkpoint())
    assert answer.read_attempts == 0
    assert answer.closed
    assert [r.getMessage() for r in caplog.records if r.name == LOGGER] == logged


# --- env (AC-10 webhook half) ------------------------------------------------------------------


def test_secret_from_env_is_none_when_unset_or_empty() -> None:
    assert webhook_secret_from_env({}) is None
    assert webhook_secret_from_env({ENV_WEBHOOK_SECRET: ""}) is None


def test_secret_from_env_refuses_under_32_bytes_without_echo() -> None:
    short = "atlas-short-invented-secret-31b"
    assert len(short) == 31
    with pytest.raises(InvalidRequestError) as caught:
        webhook_secret_from_env({ENV_WEBHOOK_SECRET: short})
    assert short not in str(caught.value)
    assert str(caught.value) == "webhook secret is too short"


def test_secret_from_env_accepts_32_bytes() -> None:
    value = "atlas-invented-secret-32-bytes!!"
    assert webhook_secret_from_env({ENV_WEBHOOK_SECRET: value}) == value.encode()


def test_from_env_without_a_url_is_the_null_notifier() -> None:
    assert isinstance(HttpWebhookNotifier.from_env({}), NullWebhookNotifier)
    assert isinstance(
        HttpWebhookNotifier.from_env({ENV_WEBHOOK_SECRET: SECRET.decode()}), NullWebhookNotifier
    )


@pytest.mark.parametrize(
    "environ",
    [
        pytest.param(
            {
                ENV_WEBHOOK_OUTBOUND_URL: "http://chat.thebureau.invalid/hooks",
                ENV_WEBHOOK_SECRET: SECRET.decode(),
            },
            id="non-https",
        ),
        pytest.param({ENV_WEBHOOK_OUTBOUND_URL: URL}, id="no-secret"),
        pytest.param({ENV_WEBHOOK_OUTBOUND_URL: URL, ENV_WEBHOOK_SECRET: ""}, id="empty-secret"),
    ],
)
def test_from_env_refuses_a_bad_url_or_a_missing_secret(environ: dict[str, str]) -> None:
    with pytest.raises(InvalidRequestError) as caught:
        HttpWebhookNotifier.from_env(environ)
    assert "thebureau.invalid" not in str(caught.value)


def test_from_env_with_https_and_a_secret_is_the_http_notifier() -> None:
    notifier = HttpWebhookNotifier.from_env(
        {ENV_WEBHOOK_OUTBOUND_URL: URL, ENV_WEBHOOK_SECRET: SECRET.decode()}
    )
    assert isinstance(notifier, HttpWebhookNotifier)
