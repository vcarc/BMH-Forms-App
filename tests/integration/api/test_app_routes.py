"""
Integration tests for app-level routes: /health, /api/timezone, /admin/cache/stats.
"""

import pytest
from datetime import datetime
from unittest.mock import patch
from app.extensions import db


class TestHealthRoute:
    """Test /health endpoint."""

    def test_health_returns_200_and_healthy(self, client):
        response = client.get("/health")
        assert response.status_code == 200
        data = response.get_json()
        assert data["status"] == "healthy"
        assert datetime.fromisoformat(data["timestamp"])
        assert response.mimetype == "application/json"
        assert data.get("environment") == "testing"

    def test_a_failed_dependency_gives_503_without_the_exception_text(self, app, client):
        app.config["TESTING"] = False
        try:
            with patch.object(db.session, "execute", side_effect=RuntimeError("mysql://user@db-host/secret")):
                response = client.get("/health")
        finally:
            app.config["TESTING"] = True
        assert response.status_code == 503
        assert response.get_json()["status"] == "unhealthy"
        assert "db-host" not in response.get_data(as_text=True)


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
        with client.session_transaction() as session:
            session['user_timezone'] = 'America/Sao_Paulo'
            session['user_timezone_offset'] = -180
        response = client.post("/api/timezone", json={})
        assert response.status_code == 200
        assert response.json == {'success': True}
        with client.session_transaction() as session:
            assert session['user_timezone'] == 'America/Sao_Paulo'
            assert session['user_timezone_offset'] == -180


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
        assert isinstance(data["stats"], dict)
        assert response.cache_control.no_store is True
        assert "timestamp" in data

@pytest.mark.parametrize('unavailable', [False, True], ids=['database-ready', 'database-unavailable'])
def test_health_checks_database_outside_testing(app, client, monkeypatch, unavailable):
    monkeypatch.setitem(app.config, 'TESTING', False)
    monkeypatch.setitem(app.config, 'CACHE_TYPE', 'SimpleCache')
    failure = RuntimeError('Synthetic database outage') if unavailable else None
    with patch.object(db.session, 'execute', side_effect=failure) as execute:
        response = client.get('/health')
    execute.assert_called_once()
    assert str(execute.call_args.args[0]) == 'SELECT 1'
    assert response.status_code == (503 if unavailable else 200)
    assert response.json['status'] == ('unhealthy' if unavailable else 'healthy')
    assert 'environment' not in response.json
