"""Signed inbound webhook route `POST /v1/webhooks/inbound` (AC-2, AC-3, AC-4; R-1, R-2, R-3).

Pins, through the HTTP surface:
- the signature is checked on the raw bytes before any parsing, and every refusal is the fixed
  401 `{"error":"unauthorized"}` with `www-authenticate: Bearer` (an app with no secret refuses
  every call, D-8);
- a signed body that fails the schema is 400 `{"error":"invalid_request"}` without echoing input;
- a body over 65,536 bytes is 413 before any signature work;
- five identical signed deliveries apply once, and a replay after the worker drained the run
  still applies nothing (AC-2 for `checkpoint_decide`, AC-3 for `run_message`).

The stub-store cases run anywhere. The Postgres cases skip without a local Postgres 17 and run
in PR CI.
"""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any, cast

import httpx2
import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from bureau.api.app import create_app
from bureau.exceptions import DuplicateDeliveryError, InvalidRequestError
from bureau.models import Checkpoint, CheckpointOption, Command, Run
from bureau.providers.webhook_notifier import HttpWebhookNotifier
from bureau.repositories.postgres import PostgresStore
from bureau.repositories.protocols import Store
from bureau.rules.interview import SPEC_SLOTS
from bureau.rules.webhooks import SIGNATURE_HEADER, sign_body

BASE_URL = "https://api.thebureau.invalid"
PATH = "/v1/webhooks/inbound"
SECRET = b"atlas-invented-webhook-secret-0123456789"
OTHER_SECRET = b"atlas-invented-webhook-secret-9876543210"
UNAUTHORIZED = b'{"error":"unauthorized"}'
MAX_BODY = 65_536
CONCURRENCY = 5
PROJECT = "atlas-service"
REPO = "acme-org/atlas-service"
NOW = datetime(2026, 12, 7, tzinfo=UTC)
RUN_SLUG = "20261207-atlas-inbound"
SENTINEL = "SENTINEL-caller-value-5521"


def _body(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, separators=(",", ":")).encode()


def _message_body(run_slug: str = RUN_SLUG, key: str = "dlv-atlas-0001") -> bytes:
    return _body(
        {
            "action": "run_message",
            "delivery_key": key,
            "run_slug": run_slug,
            "message": "Please also cover the export edge case",
        }
    )


def _decide_body(checkpoint_id: int, key: str = "dlv-atlas-0001") -> bytes:
    return _body(
        {
            "action": "checkpoint_decide",
            "delivery_key": key,
            "checkpoint_id": checkpoint_id,
            "decision": "approve",
            "actor": "chat-bridge",
        }
    )


def _signed(body: bytes, secret: bytes = SECRET) -> dict[str, str]:
    return {
        SIGNATURE_HEADER: sign_body(secret, "inbound", body),
        "content-type": "application/json",
    }


def _post(client: TestClient, body: bytes, headers: dict[str, str] | None = None) -> Any:
    return client.post(PATH, content=body, headers=headers or {})


def _assert_unauthorized(resp: Any) -> None:
    assert resp.status_code == 401
    assert resp.content == UNAUTHORIZED
    assert resp.headers["www-authenticate"] == "Bearer"


def _digest(body: bytes) -> str:
    return sign_body(SECRET, "inbound", body).removeprefix("sha256=")


def _bad_signature_headers(body: bytes) -> list[Any]:
    """Every refused signature shape for `body`, signed or not."""
    # One byte changed inside a value, so the tampered body is still schema-valid JSON.
    tampered = body.replace(b"export", b"exporT", 1)
    assert tampered != body and len(tampered) == len(body)
    return [
        pytest.param({}, body, id="missing-header"),
        pytest.param({SIGNATURE_HEADER: _digest(body)}, body, id="no-prefix"),
        pytest.param({SIGNATURE_HEADER: "sha256=" + "g" * 64}, body, id="non-hex"),
        pytest.param({SIGNATURE_HEADER: "sha256=" + _digest(body)[:-2]}, body, id="wrong-length"),
        pytest.param(_signed(body, OTHER_SECRET), body, id="other-secret"),
        pytest.param(_signed(body), tampered, id="one-byte-tamper"),
        pytest.param(
            {SIGNATURE_HEADER: sign_body(SECRET, "outbound", body)}, body, id="outbound-signed"
        ),
    ]


# --- stub-store cases (no database) ------------------------------------------------------------


def _run(slug: str = RUN_SLUG) -> Run:
    return Run(
        id=7,
        slug=slug,
        project_id=1,
        project_slug=PROJECT,
        campaign_id=None,
        title="Usage export",
        workflow="build-review-cold",
        status="running",
        phase="coding",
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
        question="Merge the pull request?",
        options=(CheckpointOption(1, "approve", "Approve"),),
        signals=(),
        decision_text=None,
        decided_source=None,
        raised_at=NOW,
        resolved_at=None,
    )


class _StubStore:
    """Records every store call, reads included, so a refused request can assert zero calls."""

    def __init__(self, *, duplicate: bool = False, applied: bool = True) -> None:
        self.duplicate = duplicate
        self.applied = applied
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def get_run_by_slug(self, slug: str) -> Run | None:
        self.calls.append(("get_run_by_slug", {"slug": slug}))
        return _run() if slug == RUN_SLUG else None

    def get_checkpoint(self, checkpoint_id: int) -> Checkpoint | None:
        self.calls.append(("get_checkpoint", {"checkpoint_id": checkpoint_id}))
        return _checkpoint() if checkpoint_id == 11 else None

    def append_command(self, **kwargs: Any) -> Command:
        self.calls.append(("append_command", kwargs))
        if self.duplicate:
            raise DuplicateDeliveryError("delivery already applied")
        return Command(
            id=1,
            run_id=kwargs["run_id"],
            source=kwargs["source"],
            kind=kwargs["kind"],
            actor=kwargs["actor"],
            body_text=kwargs["body_text"],
            processed_at=None,
            created_at=NOW,
        )

    def decide_checkpoint(self, checkpoint_id: int, **kwargs: Any) -> tuple[Checkpoint, bool]:
        self.calls.append(("decide_checkpoint", {"checkpoint_id": checkpoint_id, **kwargs}))
        if self.duplicate:
            raise DuplicateDeliveryError("delivery already applied")
        return _checkpoint(), self.applied


def _client(stub: _StubStore, secret: bytes | None = SECRET) -> TestClient:
    # Safe: the tests drive only the Store methods `_StubStore` implements; any other call
    # fails loudly with AttributeError (a 500 the status asserts would catch).
    return TestClient(create_app(cast(Store, stub), webhook_secret=secret), base_url=BASE_URL)


@pytest.mark.parametrize(("headers", "body"), _bad_signature_headers(_message_body()))
def test_bad_signature_is_401_before_any_store_call(headers: dict[str, str], body: bytes) -> None:
    stub = _StubStore()
    _assert_unauthorized(_post(_client(stub), body, headers))
    assert stub.calls == []


def test_app_without_a_secret_refuses_every_call() -> None:
    stub = _StubStore()
    body = _message_body()
    for secret in (SECRET, b""):
        _assert_unauthorized(
            _post(
                _client(stub, secret=None),
                body,
                {SIGNATURE_HEADER: sign_body(secret, "inbound", body)},
            )
        )
    _assert_unauthorized(_post(_client(stub, secret=None), body))
    assert stub.calls == []


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({}, id="missing-header"),
        pytest.param({SIGNATURE_HEADER: "sha256=" + "0" * 64}, id="wrong-digest"),
    ],
)
def test_unparseable_body_with_a_bad_signature_is_401_not_400(headers: dict[str, str]) -> None:
    # The signature is checked before parsing: an unsigned caller never learns the schema.
    stub = _StubStore()
    _assert_unauthorized(_post(_client(stub), b"{not json", headers))
    _assert_unauthorized(_post(_client(stub), _body({"action": "nope"}), headers))
    assert stub.calls == []


def test_other_routes_answer_without_www_authenticate() -> None:
    resp = _client(_StubStore()).get("/v1/runs/20261207-no-such-run")
    assert (resp.status_code, resp.json()) == (404, {"error": "not_found"})
    assert "www-authenticate" not in resp.headers


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(f"not json {SENTINEL}".encode(), id="non-json"),
        pytest.param(
            _body(
                {
                    "action": "run_message",
                    "delivery_key": f"{SENTINEL} has spaces",
                    "run_slug": RUN_SLUG,
                    "message": "hi",
                }
            ),
            id="bad-delivery-key",
        ),
        pytest.param(
            _body(
                {
                    "action": "checkpoint_decide",
                    "delivery_key": "dlv-atlas-0001",
                    "checkpoint_id": 0,
                    "decision": SENTINEL,
                }
            ),
            id="checkpoint-id-zero",
        ),
        pytest.param(
            _body(
                {
                    "action": "run_message",
                    "delivery_key": "dlv-atlas-0001",
                    "run_slug": RUN_SLUG,
                    "message": SENTINEL,
                    SENTINEL: "extra",
                }
            ),
            id="extra-field",
        ),
        pytest.param(
            _body({"action": SENTINEL, "delivery_key": "dlv-atlas-0001"}), id="unknown-action"
        ),
        pytest.param(_body({"delivery_key": SENTINEL}), id="no-action"),
        pytest.param(b"[]", id="json-array"),
    ],
)
def test_signed_but_invalid_body_is_400_without_echo(body: bytes) -> None:
    stub = _StubStore()
    resp = _post(_client(stub), body, _signed(body))
    assert resp.status_code == 400
    assert resp.content == b'{"error":"invalid_request"}'
    assert SENTINEL not in resp.text
    assert "www-authenticate" not in resp.headers
    assert stub.calls == []


@pytest.mark.parametrize("secret", [SECRET, None])
def test_oversized_body_is_413_before_signature_work(secret: bytes | None) -> None:
    stub = _StubStore()
    body = b" " * (MAX_BODY + 1)
    for headers in ({}, _signed(body)):
        resp = _post(_client(stub, secret=secret), body, headers)
        assert (resp.status_code, resp.content) == (413, b'{"error":"payload_too_large"}')
    assert stub.calls == []


def test_boolean_checkpoint_id_is_400_and_reaches_no_store() -> None:
    stub = _StubStore()
    body = _body(
        {
            "action": "checkpoint_decide",
            "delivery_key": "dlv-atlas-0001",
            "checkpoint_id": True,
            "decision": "approve",
        }
    )
    resp = _post(_client(stub), body, _signed(body))
    assert (resp.status_code, resp.content) == (400, b'{"error":"invalid_request"}')
    assert stub.calls == []


@pytest.mark.parametrize("secret", [b"", b"x" * 31])
def test_short_webhook_secret_is_refused_at_app_creation(secret: bytes) -> None:
    with pytest.raises(InvalidRequestError) as caught:
        create_app(cast(Store, _StubStore()), webhook_secret=secret)
    assert str(caught.value) == "webhook secret is too short"


def test_webhook_secret_of_exactly_32_bytes_is_accepted() -> None:
    secret = b"atlas-invented-secret-32-bytes!!"
    assert len(secret) == 32
    body = _message_body()
    client = TestClient(
        create_app(cast(Store, _StubStore()), webhook_secret=secret), base_url=BASE_URL
    )
    resp = _post(client, body, _signed(body, secret))
    assert (resp.status_code, resp.json()) == (200, {"status": "applied"})


def test_body_of_exactly_the_cap_is_accepted() -> None:
    stub = _StubStore()
    payload = _message_body()
    body = payload + b" " * (MAX_BODY - len(payload))  # JSON allows trailing whitespace
    assert len(body) == MAX_BODY
    resp = _post(_client(stub), body, _signed(body))
    assert (resp.status_code, resp.json()) == (200, {"status": "applied"})


def test_signed_run_message_applies_through_the_shared_service() -> None:
    stub = _StubStore()
    resp = _post(
        _client(stub),
        _message_body(key="dlv-atlas-0007"),
        _signed(_message_body(key="dlv-atlas-0007")),
    )
    assert (resp.status_code, resp.json()) == (200, {"status": "applied"})
    [call] = [kwargs for name, kwargs in stub.calls if name == "append_command"]
    assert (call["delivery_key"], call["source"], call["actor"]) == (
        "dlv-atlas-0007",
        "webhook",
        "webhook",
    )


@pytest.mark.parametrize(
    ("stub", "status"),
    [
        pytest.param(_StubStore(duplicate=True), "duplicate", id="duplicate"),
        pytest.param(_StubStore(applied=False), "already_resolved", id="already-resolved"),
    ],
)
def test_signed_checkpoint_decide_reports_the_store_outcome(stub: _StubStore, status: str) -> None:
    body = _decide_body(11)
    resp = _post(_client(stub), body, _signed(body))
    assert (resp.status_code, resp.json()) == (200, {"status": status})


def test_outbound_card_replayed_at_the_inbound_route_is_401() -> None:
    # The exact bytes and header the notifier sent, posted back with the same shared secret.
    sent: list[httpx2.Request] = []

    def capture(request: httpx2.Request) -> httpx2.Response:
        request.read()
        sent.append(request)
        return httpx2.Response(200)

    notifier = HttpWebhookNotifier(
        "https://chat.thebureau.invalid/hooks", SECRET, transport=httpx2.MockTransport(capture)
    )
    notifier.checkpoint_opened(_run(), _checkpoint())
    [card] = sent

    stub = _StubStore()
    headers = {
        SIGNATURE_HEADER: card.headers[SIGNATURE_HEADER],
        "content-type": card.headers["content-type"],
    }
    _assert_unauthorized(_post(_client(stub), card.content, headers))
    assert stub.calls == []


def test_signed_request_for_an_unknown_run_is_404() -> None:
    body = _message_body(run_slug="20261207-no-such-run")
    resp = _post(_client(_StubStore()), body, _signed(body))
    assert (resp.status_code, resp.content) == (404, b'{"error":"not_found"}')
    assert "www-authenticate" not in resp.headers


# --- Postgres cases (CI) -----------------------------------------------------------------------


def _count(dsn: str, sql: str, params: tuple[object, ...] = ()) -> int:
    with psycopg.connect(dsn) as conn:
        row = conn.execute(sql, params).fetchone()
    assert row is not None
    return int(row[0])


def _commands(dsn: str, run_id: int, kind: str) -> int:
    return _count(
        dsn,
        "select count(*) from bureau.commands where run_id = %s and kind = %s",
        (run_id, kind),
    )


def _jobs_total(dsn: str, run_id: int) -> int:
    return _count(dsn, "select count(*) from bureau.worker_jobs where run_id = %s", (run_id,))


def _active_jobs(dsn: str, run_id: int) -> int:
    return _count(
        dsn,
        "select count(*) from bureau.worker_jobs"
        " where run_id = %s and status in ('pending', 'leased')",
        (run_id,),
    )


def _table_totals(dsn: str) -> tuple[int, int, int]:
    return (
        _count(dsn, "select count(*) from bureau.commands"),
        _count(dsn, "select count(*) from bureau.webhook_deliveries"),
        _count(dsn, "select count(*) from bureau.worker_jobs"),
    )


def _checkpoint_row(dsn: str, checkpoint_id: int) -> tuple[Any, ...]:
    with psycopg.connect(dsn) as conn:
        row = conn.execute(
            "select status, decision_text, decided_source, resolved_at"
            " from bureau.checkpoints where id = %s",
            (checkpoint_id,),
        ).fetchone()
    assert row is not None
    return tuple(row)


def _drain_run(store: PostgresStore, run_id: int, *, dsn: str) -> None:
    """The drain recipe: lease the run's job, mark its commands processed, complete without a
    requeue, and leave no pending or leased job behind."""
    job = store.claim_next_job(worker_id="drain-worker")
    assert job is not None and job.run_id == run_id
    store.mark_commands_processed(
        [c.id for c in store.list_commands(run_id, unprocessed_only=True)]
    )
    assert store.complete_job(job.job_id, worker_id="drain-worker", requeue_unprocessed=False)
    assert _active_jobs(dsn, run_id) == 0


def _race(app: FastAPI, body: bytes, headers: dict[str, str]) -> list[tuple[int, Any]]:
    """Five threads, each with its own client, post the identical signed bytes together."""
    barrier = threading.Barrier(CONCURRENCY)

    def attempt(_: int) -> tuple[int, Any]:
        client = TestClient(app, base_url=BASE_URL)
        barrier.wait(timeout=10)
        resp = client.post(PATH, content=body, headers=headers)
        return resp.status_code, resp.json()

    with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
        return list(pool.map(attempt, range(CONCURRENCY)))


def _assert_one_applied(results: list[tuple[int, Any]]) -> None:
    assert [code for code, _ in results] == [200] * CONCURRENCY
    statuses = sorted(payload["status"] for _, payload in results)
    assert statuses == ["applied"] + ["duplicate"] * (CONCURRENCY - 1)


def _register_project(client: TestClient) -> None:
    resp = client.post("/v1/projects", json={"slug": PROJECT, "github_repo": REPO})
    assert resp.status_code == 201, resp.text


def _run_create(client: TestClient, slug: str) -> int:
    _register_project(client)
    resp = client.post(
        "/v1/runs", json={"slug": slug, "project_slug": PROJECT, "title": "Usage export"}
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["run"]["id"])


def _grill_checkpoint(client: TestClient, slug: str) -> tuple[int, int]:
    """An `interview_start` run parked at its open grill checkpoint: (run_id, checkpoint_id)."""
    _register_project(client)
    resp = client.post(
        "/v1/interviews",
        json={
            "slug": slug,
            "project_slug": PROJECT,
            "title": "Usage export",
            "initial_prompt": "Export nightly usage reports.",
        },
    )
    assert resp.status_code == 201, resp.text
    run_id = int(resp.json()["run"]["id"])
    answers = [{"slot": slot, "value": f"{slot} answer"} for slot in SPEC_SLOTS]
    resp = client.post(f"/v1/interviews/{slug}/answers", json={"answers": answers})
    assert resp.status_code == 200, resp.text
    resp = client.post(f"/v1/interviews/{slug}/finish")
    assert resp.status_code == 200, resp.text
    cp = resp.json()["checkpoint"]
    assert (cp["kind"], cp["status"]) == ("grill", "open")
    return run_id, int(cp["id"])


@pytest.mark.postgres
def test_every_401_writes_nothing(store: PostgresStore, migrated_db_urls: dict[str, str]) -> None:
    dsn = migrated_db_urls["owner"]
    app = create_app(store, webhook_secret=SECRET)
    client = TestClient(app, base_url=BASE_URL)
    run_id = _run_create(client, RUN_SLUG)
    _drain_run(store, run_id, dsn=dsn)
    before = _table_totals(dsn)

    body = _message_body()
    for param in _bad_signature_headers(body):
        headers, sent = param.values
        _assert_unauthorized(_post(client, sent, headers))
    no_secret = TestClient(create_app(store), base_url=BASE_URL)
    _assert_unauthorized(_post(no_secret, body, _signed(body)))

    assert _table_totals(dsn) == before


@pytest.mark.postgres
def test_signed_unknown_checkpoint_is_404_and_claims_no_delivery(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    dsn = migrated_db_urls["owner"]
    client = TestClient(create_app(store, webhook_secret=SECRET), base_url=BASE_URL)
    body = _decide_body(987654)
    resp = _post(client, body, _signed(body))
    assert (resp.status_code, resp.content) == (404, b'{"error":"not_found"}')
    assert _count(dsn, "select count(*) from bureau.webhook_deliveries") == 0


@pytest.mark.postgres
@pytest.mark.parametrize("case", ["grill", "external_action"])
def test_concurrent_checkpoint_decide_applies_once_and_replay_after_drain_is_a_no_op(
    case: str, store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    dsn = migrated_db_urls["owner"]
    app = create_app(store, webhook_secret=SECRET)
    setup = TestClient(app, base_url=BASE_URL)
    slug = f"20261207-atlas-decide-{case.replace('_', '-')}"
    if case == "grill":
        run_id, checkpoint_id = _grill_checkpoint(setup, slug)
    else:
        run_id = _run_create(setup, slug)
        _drain_run(store, run_id, dsn=dsn)
        checkpoint_id = store.create_checkpoint(
            run_id=run_id,
            kind="external_action",
            question="Merge the pull request?",
            options=(
                CheckpointOption(1, "approve", "Approve"),
                CheckpointOption(2, "hold", "Hold"),
            ),
        ).id
    assert _active_jobs(dsn, run_id) == 0
    decides_before = _commands(dsn, run_id, "checkpoint_decide")
    jobs_before = _jobs_total(dsn, run_id)

    body = _decide_body(checkpoint_id, key="dlv-atlas-0001")
    headers = _signed(body)
    _assert_one_applied(_race(app, body, headers))

    assert _commands(dsn, run_id, "checkpoint_decide") == decides_before + 1
    assert _jobs_total(dsn, run_id) == jobs_before + 1
    if case == "grill":
        run = store.get_run_by_id(run_id)
        assert run is not None and (run.status, run.phase) == ("queued", "queued")
    snapshot = _checkpoint_row(dsn, checkpoint_id)
    assert snapshot[0] == "resolved"
    assert (snapshot[1], snapshot[2]) == ("approve", "webhook")

    _drain_run(store, run_id, dsn=dsn)
    resp = _post(setup, body, headers)
    assert (resp.status_code, resp.json()) == (200, {"status": "duplicate"})
    assert _checkpoint_row(dsn, checkpoint_id) == snapshot
    assert _commands(dsn, run_id, "checkpoint_decide") == decides_before + 1
    assert _jobs_total(dsn, run_id) == jobs_before + 1
    assert _active_jobs(dsn, run_id) == 0


@pytest.mark.postgres
def test_concurrent_run_message_applies_once_and_replay_after_drain_enqueues_nothing(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    dsn = migrated_db_urls["owner"]
    app = create_app(store, webhook_secret=SECRET)
    setup = TestClient(app, base_url=BASE_URL)
    run_id = _run_create(setup, RUN_SLUG)
    _drain_run(store, run_id, dsn=dsn)
    messages_before = _commands(dsn, run_id, "message")
    jobs_before = _jobs_total(dsn, run_id)

    body = _message_body(key="dlv-atlas-0001")
    headers = _signed(body)
    _assert_one_applied(_race(app, body, headers))

    assert _commands(dsn, run_id, "message") == messages_before + 1
    assert _jobs_total(dsn, run_id) == jobs_before + 1

    # Marks the new message processed too, so a requeue could only come from the replay.
    _drain_run(store, run_id, dsn=dsn)
    resp = _post(setup, body, headers)
    assert (resp.status_code, resp.json()) == (200, {"status": "duplicate"})
    assert _commands(dsn, run_id, "message") == messages_before + 1
    assert _jobs_total(dsn, run_id) == jobs_before + 1
    assert _active_jobs(dsn, run_id) == 0
