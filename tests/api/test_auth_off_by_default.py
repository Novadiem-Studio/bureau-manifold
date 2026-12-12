"""The bearer gate is opt-in (AC-11): `create_app(store)` installs no middleware and stays open."""

from __future__ import annotations

from typing import Any, cast

from fastapi.testclient import TestClient

from bureau.api.app import create_app
from bureau.api.auth import BearerAuthMiddleware
from bureau.repositories.protocols import Store


class _Stub:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def list_projects(self, *, limit: int = 50) -> list[Any]:
        self.calls.append("list_projects")
        return []


def test_no_auth_config_means_no_bearer_middleware_and_an_open_api() -> None:
    stub = _Stub()
    app = create_app(cast(Store, stub))
    installed: list[object] = [m.cls for m in app.user_middleware]
    assert BearerAuthMiddleware not in installed

    resp = TestClient(app, base_url="https://api.thebureau.invalid").get("/v1/projects")
    assert (resp.status_code, resp.json()) == (200, {"projects": []})
    assert stub.calls == ["list_projects"]
