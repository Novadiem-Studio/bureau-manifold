"""Pure model routing, fixer escalation rungs, and locked reviewer floor rules (FR-6)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from bureau.exceptions import InvalidRequestError
from bureau.models import RoutingPolicySnapshot, RuntimeId, TierName

TIER_ORDER: dict[TierName, int] = {
    "cheap": 0,
    "standard": 1,
    "strong": 2,
    "frontier": 3,
    "escalated": 4,
}

REVIEWER_ROLES = frozenset({"challenger", "cold_reviewer"})

# Flat-rate subscription hosts (checkpoint 01). Every other host is metered and needs the
# project's `allow_third_party_review` flag.
SUBSCRIPTION_HOSTS = frozenset({"claude", "openai"})

# A provider-reported model id must match this before it is stored over the alias (D-12).
MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,127}$")


def assert_host_permitted(host: str, *, allow_third_party_review: bool) -> None:
    """Refuse a metered host unless the project allows third-party review (D-10)."""
    if host in SUBSCRIPTION_HOSTS or allow_third_party_review:
        return
    raise InvalidRequestError("third-party host requires allow_third_party_review")


@dataclass(frozen=True)
class ResolvedModelRoute:
    role: str
    runtime: RuntimeId
    tier: TierName
    configured_model: str
    actual_model: str
    override_reason: str | None


def max_tier(first: TierName, second: TierName) -> TierName:
    return first if TIER_ORDER[first] >= TIER_ORDER[second] else second


def resolve_role_model(
    snapshot: RoutingPolicySnapshot,
    *,
    runtime: RuntimeId,
    role: str,
    bounce_no: int = 0,
    requested_tier: TierName | None = None,
) -> ResolvedModelRoute:
    """Resolve model for `role`, enforcing reviewer floor and escalation rungs."""
    policy = snapshot.roles.get(role)
    if policy is None:
        raise InvalidRequestError(f"unknown role: {role}")

    base_tier = policy.default_tier
    configured_model = snapshot.tier_models.get((runtime, base_tier))
    if configured_model is None:
        raise InvalidRequestError(f"missing routing tier ({runtime}, {base_tier})")

    target_tier = requested_tier if requested_tier is not None else base_tier
    override_reason: str | None = None

    if requested_tier is not None and requested_tier != base_tier:
        override_reason = f"operator_tier:{requested_tier}"

    # Reviewers have a locked minimum floor (strong); downgrading below floor is refused
    floor = max_tier(policy.floor_tier, "strong") if role in REVIEWER_ROLES else policy.floor_tier
    if TIER_ORDER[target_tier] < TIER_ORDER[floor]:
        raise InvalidRequestError(f"role {role} cannot run below floor tier {floor}")

    # Producer bounce escalation: standard -> strong -> escalated
    if bounce_no > 0 and role not in REVIEWER_ROLES:
        clamped_bounce = min(bounce_no, 2)
        rung_tier = snapshot.escalation_rungs.get((runtime, clamped_bounce))
        if rung_tier is not None and TIER_ORDER[rung_tier] > TIER_ORDER[target_tier]:
            target_tier = rung_tier
            override_reason = f"fixer_escalation_bounce_{bounce_no}"

    actual_model = snapshot.tier_models.get((runtime, target_tier))
    if actual_model is None:
        raise InvalidRequestError(f"missing routing tier ({runtime}, {target_tier})")

    return ResolvedModelRoute(
        role=role,
        runtime=runtime,
        tier=target_tier,
        configured_model=configured_model,
        actual_model=actual_model,
        override_reason=override_reason,
    )
