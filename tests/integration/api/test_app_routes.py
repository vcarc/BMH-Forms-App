"""
Integration tests for app-level routes: /health, /api/timezone, /admin/cache/stats.
"""

import pytest


@pytest.mark.integration
class TestHealthRoute:
    """Test /health endpoint."""

    def test_health_returns_200_and_healthy(self, client):
        response = client.get("/health")
        assert response.status_code == 200
        data = response.get_json()
        assert data["status"] == "healthy"
        assert "timestamp" in data
        assert data.get("environment") == "testing"

    def test_health_returns_json(self, client):
        response = client.get("/health")
        assert response.content_type == "application/json"


@pytest.mark.integration
class TestTimezoneApiRoute:
    """Test /api/timezone POST."""

    def test_timezone_post_stores_in_session(self, client):
        response = client.post(
            "/api/timezone",
            json={"timezone": "America/Sao_Paulo", "offset": -180},
            content_type="application/json",
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data.get("success") is True
        with client.session_transaction() as sess:
            assert sess.get("user_timezone") == "America/Sao_Paulo"
            assert sess.get("user_timezone_offset") == -180

    def test_timezone_post_empty_body_ok(self, client):
        response = client.post("/api/timezone", json={}, content_type="application/json")
        assert response.status_code == 200


@pytest.mark.integration
class TestAdminCacheStatsRoute:
    """Test /admin/cache/stats."""

    def test_cache_stats_requires_auth(self, client):
        response = client.get("/admin/cache/stats")
        assert response.status_code == 302
        assert response.location == '/login'

    def test_cache_stats_requires_admin(self, authenticated_client):
        response = authenticated_client.get("/admin/cache/stats")
        assert response.status_code == 302
        assert response.location == '/home/'

    def test_cache_stats_success(self, admin_client):
        response = admin_client.get("/admin/cache/stats")
        assert response.status_code == 200
        data = response.get_json()
        assert data.get("success") is True
        assert "stats" in data
        assert "timestamp" in data