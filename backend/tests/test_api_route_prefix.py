from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app.core.postgres import get_postgres_session
from backend.app.main import app
from backend.app.routers import families as families_router
from backend.app.routers import panels as panels_router
from backend.app.routers import projects as projects_router
from backend.app.schemas import FamilyCatalogPageOut
from backend.app.services.access_control import CurrentUser


def _route_paths() -> set[str]:
    # Starlette 1.x wraps included-router routes in an opaque _IncludedRouter
    # instead of flattening them into app.routes, so enumerate via the OpenAPI
    # schema (a stable public interface) which exposes the full route paths.
    return set(app.openapi().get("paths", {}))


def test_application_routes_are_mounted_under_api_prefix() -> None:
    paths = _route_paths()

    # Every route the API serves, a router added later included: none outside /api.
    assert paths and sorted(path for path in paths if not path.startswith("/api/")) == []
    assert "/api/projects" in paths
    assert "/api/panels" in paths
    assert "/api/families" in paths
    assert "/api/auth/login" in paths
    assert "/api/admin/clickhouse/variants" in paths


def test_unprefixed_application_routes_are_not_registered() -> None:
    paths = _route_paths()

    assert "/projects" not in paths
    assert "/panels" not in paths
    assert "/families" not in paths
    assert "/auth/login" not in paths
    assert "/admin/clickhouse/variants" not in paths


def test_api_collection_roots_answer_without_slash_and_404_with_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_overrides = dict(app.dependency_overrides)
    app.state.skip_startup_tasks = True

    user = CurrentUser(
        id="user1",
        username="viewer@example.com",
        email="viewer@example.com",
        role="viewer",
        created_at=datetime.now(timezone.utc),
    )

    async def override_get_postgres_session():
        yield object()

    async def override_get_current_user():
        return user

    async def fake_empty_list(*args, **kwargs):
        return []

    app.dependency_overrides[get_postgres_session] = override_get_postgres_session
    app.dependency_overrides[projects_router.get_current_user] = override_get_current_user
    app.dependency_overrides[panels_router.get_current_user] = override_get_current_user
    app.dependency_overrides[families_router.get_current_user] = override_get_current_user
    empty_page = {"total": 0, "sample_total": 0, "page": 1, "page_size": 50, "items": []}

    async def fake_empty_page(*args, **kwargs):
        return FamilyCatalogPageOut.model_validate(empty_page)

    monkeypatch.setattr(projects_router, "list_project_catalog", fake_empty_list)
    monkeypatch.setattr(panels_router, "list_panels_data", fake_empty_list)
    monkeypatch.setattr(families_router, "list_family_catalog_page", fake_empty_page)

    try:
        with TestClient(app) as client:
            for path, empty in (("/api/projects", []), ("/api/panels", []), ("/api/families", empty_page)):
                response = client.get(path, follow_redirects=False)

                assert response.status_code == 200
                assert response.json() == empty
                assert "location" not in response.headers

                with_slash = client.get(f"{path}/", follow_redirects=False)

                assert with_slash.status_code == 404
                assert "location" not in with_slash.headers
    finally:
        app.dependency_overrides = original_overrides
