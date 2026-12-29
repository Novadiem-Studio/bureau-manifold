"""`GET /v1/ops/routing` (AC-18): the routing policy, sorted, behind auth.

The repository reads have no `order by`, so the serializer sorts. A unit test pins that order on
a snapshot built out of order; the route tests run only with Postgres 17 (PR CI) and check the
seeded values, auth and open mode.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from bureau.api.app import create_app
from bureau.api.auth import AuthConfig
from bureau.api.serializers import serialize_routing_policy
from bureau.models import RolePolicyConfig, RoutingPolicySnapshot
from bureau.repositories.postgres import PostgresStore
from tests.api._auth_tokens import bearer_headers

BASE_URL = "https://api.thebureau.invalid"
AUTH = AuthConfig(
    issuer="https://issuer.thebureau.invalid",
    audience="bureau-manifold-tests",
    hs256_secret=b"atlas-test-secret-0123456789-abcdefgh",
)

# The seed in migrations/0001_initial.sql, in the order the route must return it: tiers by
# runtime, then rank (cheap, standard, strong, frontier, escalated), not by name.
ROUTING_TIERS = [
    {"runtime": "claude", "tier": "cheap", "model_slug": "haiku"},
    {"runtime": "claude", "tier": "standard", "model_slug": "sonnet"},
    {"runtime": "claude", "tier": "strong", "model_slug": "opus"},
    {"runtime": "claude", "tier": "frontier", "model_slug": "opus"},
    {"runtime": "claude", "tier": "escalated", "model_slug": "fable"},
    {"runtime": "openai", "tier": "cheap", "model_slug": "gpt-5.6-terra"},
    {"runtime": "openai", "tier": "standard", "model_slug": "gpt-5.6-sol"},
    {"runtime": "openai", "tier": "strong", "model_slug": "gpt-5.6-sol"},
    {"runtime": "openai", "tier": "frontier", "model_slug": "gpt-6-astra"},
    {"runtime": "openai", "tier": "escalated", "model_slug": "gpt-6-astra"},
]


def _role(key: str, default: str, fresh: bool, floor: str) -> dict[str, Any]:
    return {
        "role_key": key,
        "default_tier": default,
        "fresh_context_required": fresh,
        "floor_tier": floor,
    }


ROLE_POLICIES = [
    _role("analizer", "standard", True, "standard"),
    _role("architect", "strong", True, "strong"),
    _role("challenger", "strong", True, "strong"),
    _role("cleric", "standard", True, "standard"),
    _role("cold_reviewer", "strong", True, "strong"),
    _role("conductor", "strong", False, "standard"),
    _role("mage", "standard", True, "standard"),
    _role("mechanic", "standard", True, "standard"),
    _role("scoot", "cheap", True, "cheap"),
    _role("spellwright", "standard", True, "standard"),
    _role("systemsmith", "strong", True, "standard"),
    _role("tally", "standard", True, "standard"),
]
ESCALATION_RUNGS = [
    {"runtime": "claude", "bounce_no": 1, "target_tier": "strong"},
    {"runtime": "claude", "bounce_no": 2, "target_tier": "escalated"},
    {"runtime": "openai", "bounce_no": 1, "target_tier": "strong"},
    {"runtime": "openai", "bounce_no": 2, "target_tier": "escalated"},
]
EXPECTED = {
    "routing_tiers": ROUTING_TIERS,
    "role_policies": ROLE_POLICIES,
    "escalation_rungs": ESCALATION_RUNGS,
}


def _assert_json_types(body: dict[str, Any]) -> None:
    # `==` treats True and 1 alike; the contract types are JSON booleans and integers.
    assert all(type(r["fresh_context_required"]) is bool for r in body["role_policies"])
    assert all(type(r["bounce_no"]) is int for r in body["escalation_rungs"])


def test_serializer_sorts_each_list_whatever_the_snapshot_order() -> None:
    # Every dict is built in reverse of the wanted order, so no sort can pass by accident. The
    # tiers use all five names, whose rank order differs from their alphabetical order.
    snapshot = RoutingPolicySnapshot(
        tier_models={
            ("openai", "escalated"): "atlas-model-j",
            ("openai", "frontier"): "atlas-model-i",
            ("openai", "strong"): "atlas-model-h",
            ("openai", "standard"): "atlas-model-g",
            ("openai", "cheap"): "atlas-model-f",
            ("claude", "escalated"): "atlas-model-e",
            ("claude", "frontier"): "atlas-model-d",
            ("claude", "strong"): "atlas-model-c",
            ("claude", "standard"): "atlas-model-b",
            ("claude", "cheap"): "atlas-model-a",
        },
        roles={
            "mage": RolePolicyConfig("mage", "standard", True, "standard"),
            "conductor": RolePolicyConfig("conductor", "strong", False, "standard"),
            "architect": RolePolicyConfig("architect", "strong", True, "strong"),
        },
        escalation_rungs={
            ("openai", 2): "escalated",
            ("openai", 1): "strong",
            ("claude", 2): "frontier",
            ("claude", 1): "standard",
        },
    )

    body = serialize_routing_policy(snapshot)

    assert body == {
        "routing_tiers": [
            {"runtime": "claude", "tier": "cheap", "model_slug": "atlas-model-a"},
            {"runtime": "claude", "tier": "standard", "model_slug": "atlas-model-b"},
            {"runtime": "claude", "tier": "strong", "model_slug": "atlas-model-c"},
            {"runtime": "claude", "tier": "frontier", "model_slug": "atlas-model-d"},
            {"runtime": "claude", "tier": "escalated", "model_slug": "atlas-model-e"},
            {"runtime": "openai", "tier": "cheap", "model_slug": "atlas-model-f"},
            {"runtime": "openai", "tier": "standard", "model_slug": "atlas-model-g"},
            {"runtime": "openai", "tier": "strong", "model_slug": "atlas-model-h"},
            {"runtime": "openai", "tier": "frontier", "model_slug": "atlas-model-i"},
            {"runtime": "openai", "tier": "escalated", "model_slug": "atlas-model-j"},
        ],
        "role_policies": [
            _role("architect", "strong", True, "strong"),
            _role("conductor", "strong", False, "standard"),
            _role("mage", "standard", True, "standard"),
        ],
        "escalation_rungs": [
            {"runtime": "claude", "bounce_no": 1, "target_tier": "standard"},
            {"runtime": "claude", "bounce_no": 2, "target_tier": "frontier"},
            {"runtime": "openai", "bounce_no": 1, "target_tier": "strong"},
            {"runtime": "openai", "bounce_no": 2, "target_tier": "escalated"},
        ],
    }
    assert list(body) == ["routing_tiers", "role_policies", "escalation_rungs"]
    _assert_json_types(body)


def _client(store: PostgresStore, *, auth: AuthConfig | None, bearer: bool) -> TestClient:
    app = create_app(store, auth=auth)
    headers = bearer_headers(auth) if auth is not None and bearer else None
    return TestClient(app, base_url=BASE_URL, headers=headers)


@pytest.mark.postgres
def test_routing_with_a_bearer_returns_the_seeded_policy(store: PostgresStore) -> None:
    resp = _client(store, auth=AUTH, bearer=True).get("/v1/ops/routing")

    assert resp.status_code == 200
    body = resp.json()
    assert list(body) == ["routing_tiers", "role_policies", "escalation_rungs"]
    assert [len(body[k]) for k in body] == [10, 12, 4]
    assert body == EXPECTED
    _assert_json_types(body)


@pytest.mark.postgres
def test_routing_without_a_bearer_is_401_when_auth_is_configured(store: PostgresStore) -> None:
    resp = _client(store, auth=AUTH, bearer=False).get("/v1/ops/routing")

    assert resp.status_code == 401
    assert resp.content == b'{"error":"unauthorized"}'


@pytest.mark.postgres
def test_routing_answers_in_open_mode(store: PostgresStore) -> None:
    resp = _client(store, auth=None, bearer=False).get("/v1/ops/routing")

    assert resp.status_code == 200
    assert resp.json() == EXPECTED
