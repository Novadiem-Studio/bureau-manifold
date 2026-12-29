"""`GET /v1/ops/routing` on Postgres (AC-18): the seeded routing policy, sorted, behind auth.

The repository reads have no `order by`, so the route sorts. The seed inserts tiers and roles
out of order already; the rungs go in sorted, so one test rewrites the `claude` rungs in place
first, which moves those rows to the end of the heap. Runs only with Postgres 17 (PR CI).
"""

from __future__ import annotations

from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from bureau.api.app import create_app
from bureau.api.auth import AuthConfig
from bureau.repositories.postgres import PostgresStore
from tests.api._auth_tokens import bearer_headers

pytestmark = pytest.mark.postgres

BASE_URL = "https://api.thebureau.invalid"
AUTH = AuthConfig(
    issuer="https://issuer.thebureau.invalid",
    audience="bureau-manifold-tests",
    hs256_secret=b"atlas-test-secret-0123456789-abcdefgh",
)

# The seed in migrations/0001_initial.sql, in the order the route must return it.
ROUTING_TIERS = [
    {"runtime": "claude", "tier": "cheap", "model_slug": "haiku"},
    {"runtime": "claude", "tier": "escalated", "model_slug": "fable"},
    {"runtime": "claude", "tier": "frontier", "model_slug": "opus"},
    {"runtime": "claude", "tier": "standard", "model_slug": "sonnet"},
    {"runtime": "claude", "tier": "strong", "model_slug": "opus"},
    {"runtime": "openai", "tier": "cheap", "model_slug": "gpt-5.6-terra"},
    {"runtime": "openai", "tier": "escalated", "model_slug": "gpt-6-astra"},
    {"runtime": "openai", "tier": "frontier", "model_slug": "gpt-6-astra"},
    {"runtime": "openai", "tier": "standard", "model_slug": "gpt-5.6-sol"},
    {"runtime": "openai", "tier": "strong", "model_slug": "gpt-5.6-sol"},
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


def _client(store: PostgresStore, *, auth: AuthConfig | None, bearer: bool) -> TestClient:
    app = create_app(store, auth=auth)
    headers = bearer_headers(auth) if auth is not None and bearer else None
    return TestClient(app, base_url=BASE_URL, headers=headers)


def _unsort_rungs(owner_dsn: str) -> None:
    """A no-op update writes new row versions, so a plain scan returns `claude` rows last."""
    with psycopg.connect(owner_dsn) as conn:
        conn.execute(
            "update bureau.escalation_rungs set target_tier = target_tier where runtime = 'claude'"
        )


def test_routing_with_a_bearer_returns_the_seeded_policy_sorted(
    store: PostgresStore, migrated_db_urls: dict[str, str]
) -> None:
    _unsort_rungs(migrated_db_urls["owner"])

    resp = _client(store, auth=AUTH, bearer=True).get("/v1/ops/routing")

    assert resp.status_code == 200
    body = resp.json()
    assert list(body) == ["routing_tiers", "role_policies", "escalation_rungs"]
    assert [len(body[k]) for k in body] == [10, 12, 4]
    assert body == EXPECTED
    # `==` treats True and 1 alike; the contract types are JSON booleans and integers.
    assert all(type(r["fresh_context_required"]) is bool for r in body["role_policies"])
    assert all(type(r["bounce_no"]) is int for r in body["escalation_rungs"])


def test_routing_without_a_bearer_is_401_when_auth_is_configured(store: PostgresStore) -> None:
    resp = _client(store, auth=AUTH, bearer=False).get("/v1/ops/routing")

    assert resp.status_code == 401
    assert resp.content == b'{"error":"unauthorized"}'


def test_routing_answers_in_open_mode(store: PostgresStore) -> None:
    resp = _client(store, auth=None, bearer=False).get("/v1/ops/routing")

    assert resp.status_code == 200
    assert resp.json() == EXPECTED
