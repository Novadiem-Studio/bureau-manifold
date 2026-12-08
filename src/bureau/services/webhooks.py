"""Signed inbound webhook actions, applied through the same services as REST and MCP.

The route verifies the signature and the schema; this module only maps an action onto
`control_plane` with `source="webhook"` and the delivery key, and turns the store's
at-most-once answers into a status the sender can act on.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from bureau.exceptions import DuplicateDeliveryError
from bureau.repositories.protocols import Store
from bureau.services import control_plane

InboundStatus = Literal["applied", "duplicate", "already_resolved"]


@dataclass(frozen=True)
class InboundCheckpointDecide:
    delivery_key: str
    checkpoint_id: int
    decision: str
    actor: str


@dataclass(frozen=True)
class InboundRunMessage:
    delivery_key: str
    run_slug: str
    message: str
    actor: str


InboundAction = InboundCheckpointDecide | InboundRunMessage


def apply_inbound(store: Store, action: InboundAction) -> InboundStatus:
    """Any `BureauError` other than a duplicate delivery propagates to the caller."""
    try:
        if isinstance(action, InboundCheckpointDecide):
            _, applied = control_plane.decide_checkpoint(
                store,
                checkpoint_id=action.checkpoint_id,
                decision=action.decision,
                source="webhook",
                actor=action.actor,
                delivery_key=action.delivery_key,
            )
            # Not applied means the checkpoint was already resolved; the store still
            # consumed the key, so a replay of this delivery answers "duplicate".
            return "applied" if applied else "already_resolved"
        control_plane.send_run_message(
            store,
            run_slug=action.run_slug,
            message=action.message,
            source="webhook",
            actor=action.actor,
            delivery_key=action.delivery_key,
        )
        return "applied"
    except DuplicateDeliveryError:
        return "duplicate"
