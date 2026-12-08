"""DB-free checks of the delivery key's path to the store (AC-5; D-3).

REST and MCP never carry a delivery key, so the store always receives `delivery_key=None`
from them; the webhook service passes the payload's key with `source="webhook"`, sends a
`grill` checkpoint through `ratify_spec`, and maps the store's at-most-once answers to a status.
The live-Postgres replay cases are in `tests/api/test_webhook_inbound.py`.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from bureau.api.app import create_app
from bureau.exceptions import DuplicateDeliveryError, NotFoundError
from bureau.models import Checkpoint, CheckpointKind, CheckpointOption, Command, Run
from bureau.repositories.protocols import Store
from bureau.services import webhooks

NOW = datetime(2026, 12, 7, tzinfo=UTC)
BASE_URL = "https://mcp.thebureau.invalid"
RUN_SLUG = "20261207-atlas-webhook"
MCP_HEADERS = {
    "accept": "application/json, text/event-stream",
    "content-type": "application/json",
}


def _run(phase: str = "coding") -> Run:
    return Run(
        id=7,
        slug=RUN_SLUG,
        project_id=1,
        project_slug="atlas-service",
        campaign_id=None,
        title="Usage export",
        workflow="build-review-cold",
        status="running",
        phase=phase,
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


def _checkpoint(kind: CheckpointKind) -> Checkpoint:
    return Checkpoint(
        id=11,
        run_id=7,
        seq_no=1,
        kind=kind,
        status="open",
        artifact_version_id=None,
        question="?",
        options=(CheckpointOption(1, "approve", "Approve"),),
        signals=(),
        decision_text=None,
        decided_source=None,
        raised_at=NOW,
        resolved_at=None,
    )


class _RecordingStore:
    """Answers the reads the services make, records every write, and can answer a write with
    a duplicate delivery or an already-resolved checkpoint."""

    def __init__(
        self,
        *,
        checkpoint: Checkpoint | None = None,
        applied: bool = True,
        duplicate: bool = False,
    ) -> None:
        self.run = _run()
        self.checkpoint = checkpoint
        self.applied = applied
        self.duplicate = duplicate
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def get_run_by_slug(self, slug: str) -> Run | None:
        return self.run if slug == RUN_SLUG else None

    def get_checkpoint(self, checkpoint_id: int) -> Checkpoint | None:
        return self.checkpoint

    def decide_checkpoint(self, checkpoint_id: int, **kwargs: Any) -> tuple[Checkpoint, bool]:
        self.calls.append(("decide_checkpoint", {"checkpoint_id": checkpoint_id, **kwargs}))
        if self.duplicate:
            raise DuplicateDeliveryError("delivery already applied")
        assert self.checkpoint is not None
        return self.checkpoint, self.applied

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

    def named(self, name: str) -> list[dict[str, Any]]:
        return [kwargs for call, kwargs in self.calls if call == name]


def _store(stub: _RecordingStore) -> Store:
    # Safe: each test drives only the Store methods the stub implements; any other call fails
    # loudly with AttributeError.
    return cast(Store, stub)


def _mcp_tool(client: TestClient, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    resp = client.post("/", content=json.dumps(body), headers=MCP_HEADERS)
    assert resp.status_code == 200, resp.text
    result: dict[str, Any] = resp.json()["result"]
    assert result.get("isError") is not True, json.dumps(result)[:500]
    return result


def _only_call(stub: _RecordingStore, name: str) -> dict[str, Any]:
    [call] = stub.named(name)
    return call


# --- REST and MCP: no key, passed explicitly as None -------------------------------------------


def test_rest_and_mcp_run_message_pass_no_delivery_key_to_the_store() -> None:
    rest, mcp = _RecordingStore(), _RecordingStore()
    with TestClient(create_app(_store(rest)), base_url=BASE_URL) as client:
        resp = client.post(f"/v1/runs/{RUN_SLUG}/messages", json={"message": "Keep it small."})
        assert resp.status_code == 200, resp.text
    with TestClient(create_app(_store(mcp)), base_url=BASE_URL) as client:
        _mcp_tool(client, "run_message", {"run_slug": RUN_SLUG, "message": "Keep it small."})

    for stub, source in ((rest, "web"), (mcp, "mcp")):
        call = _only_call(stub, "append_command")
        assert "delivery_key" in call and call["delivery_key"] is None
        assert call["source"] == source


@pytest.mark.parametrize("kind", ["external_action", "grill"])
def test_rest_and_mcp_checkpoint_decide_pass_no_delivery_key_to_the_store(
    kind: CheckpointKind,
) -> None:
    rest, mcp = (
        _RecordingStore(checkpoint=_checkpoint(kind)),
        _RecordingStore(checkpoint=_checkpoint(kind)),
    )
    with TestClient(create_app(_store(rest)), base_url=BASE_URL) as client:
        resp = client.post("/v1/checkpoints/11/decide", json={"decision": "approve"})
        assert resp.status_code == 200, resp.text
    with TestClient(create_app(_store(mcp)), base_url=BASE_URL) as client:
        _mcp_tool(client, "checkpoint_decide", {"checkpoint_id": 11, "decision": "approve"})

    for stub, source in ((rest, "web"), (mcp, "mcp")):
        call = _only_call(stub, "decide_checkpoint")
        assert "delivery_key" in call and call["delivery_key"] is None
        assert call["source"] == source


# --- webhook service ---------------------------------------------------------------------------


def _decide(key: str = "dlv-atlas-0001") -> webhooks.InboundCheckpointDecide:
    return webhooks.InboundCheckpointDecide(
        delivery_key=key, checkpoint_id=11, decision=" approve ", actor="chat-bridge"
    )


def _message(key: str = "dlv-atlas-0002") -> webhooks.InboundRunMessage:
    return webhooks.InboundRunMessage(
        delivery_key=key, run_slug=RUN_SLUG, message=" Ship it. ", actor="chat-bridge"
    )


def test_webhook_run_message_carries_the_payload_key_as_a_webhook_command() -> None:
    stub = _RecordingStore()
    assert webhooks.apply_inbound(_store(stub), _message("dlv-atlas-0042")) == "applied"
    call = _only_call(stub, "append_command")
    assert (call["delivery_key"], call["source"], call["actor"]) == (
        "dlv-atlas-0042",
        "webhook",
        "chat-bridge",
    )
    assert (call["kind"], call["body_text"], call["enqueue"]) == ("message", "Ship it.", True)


def test_webhook_checkpoint_decide_carries_the_payload_key() -> None:
    stub = _RecordingStore(checkpoint=_checkpoint("external_action"))
    assert webhooks.apply_inbound(_store(stub), _decide("dlv-atlas-0043")) == "applied"
    call = _only_call(stub, "decide_checkpoint")
    assert (call["delivery_key"], call["source"], call["actor"]) == (
        "dlv-atlas-0043",
        "webhook",
        "chat-bridge",
    )
    assert (call["decision_text"], call["enqueue"]) == ("approve", True)
    assert "require_run_phase" not in call


def test_webhook_grill_decision_goes_through_ratify_spec_with_the_key() -> None:
    stub = _RecordingStore(checkpoint=_checkpoint("grill"))
    assert webhooks.apply_inbound(_store(stub), _decide("dlv-atlas-0044")) == "applied"
    call = _only_call(stub, "decide_checkpoint")
    assert call["delivery_key"] == "dlv-atlas-0044"
    assert call["source"] == "webhook"
    # ratify_spec's grill transition, not the plain checkpoint path.
    assert call["require_run_phase"] == "spec_ratification"
    assert (call["set_run_status"], call["set_run_phase"]) == ("queued", "queued")


@pytest.mark.parametrize(
    "action",
    [
        pytest.param(_message(), id="run_message"),
        pytest.param(_decide(), id="checkpoint_decide"),
    ],
)
def test_duplicate_delivery_is_reported_as_duplicate(
    action: webhooks.InboundCheckpointDecide | webhooks.InboundRunMessage,
) -> None:
    stub = _RecordingStore(checkpoint=_checkpoint("external_action"), duplicate=True)
    assert webhooks.apply_inbound(_store(stub), action) == "duplicate"


def test_already_resolved_checkpoint_is_reported_as_already_resolved() -> None:
    stub = _RecordingStore(checkpoint=_checkpoint("external_action"), applied=False)
    assert webhooks.apply_inbound(_store(stub), _decide()) == "already_resolved"


def test_other_domain_errors_propagate() -> None:
    stub = _RecordingStore()
    missing = webhooks.InboundRunMessage(
        delivery_key="dlv-atlas-0045", run_slug="20261207-no-such-run", message="hi", actor="x"
    )
    with pytest.raises(NotFoundError):
        webhooks.apply_inbound(_store(stub), missing)
    stub_cp = _RecordingStore(checkpoint=None)
    with pytest.raises(NotFoundError):
        webhooks.apply_inbound(_store(stub_cp), _decide())
    assert stub.calls == [] and stub_cp.calls == []
