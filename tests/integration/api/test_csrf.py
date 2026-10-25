"""CSRF enforcement, not merely the presence of a configuration flag."""

import re

import pytest


@pytest.fixture
def protected_app(app, monkeypatch):
    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", True)
    return app


def token(client):
    response = client.get("/login")
    assert response.status_code == 200
    return (
        re.search(rb'name="csrf-token" content="([^"]+)"', response.data)
        .group(1)
        .decode()
    )


def test_missing_csrf_rejects_mutation(protected_app):
    client = protected_app.test_client()
    response = client.post("/api/timezone", json={"timezone": "UTC"})
    assert response.status_code == 400
    with client.session_transaction() as session:
        assert "user_timezone" not in session


@pytest.mark.parametrize("transport", ["header", "form"])
def test_valid_csrf_preserves_submissions(protected_app, transport):
    client = protected_app.test_client()
    value = token(client)
    if transport == "header":
        response = client.post(
            "/api/timezone", json={"timezone": "UTC"}, headers={"X-CSRFToken": value}
        )
        assert response.status_code == 200
        assert response.json == {"success": True}
        with client.session_transaction() as session:
            assert session["user_timezone"] == "UTC"
    else:
        response = client.post(
            "/verificar-cpf", data={"cpf": "invalid", "csrf_token": value}
        )
        assert response.status_code == 200
        assert response.json["valid"] is False


@pytest.mark.parametrize("invalid", ["forged", "another-session"])
def test_invalid_csrf_does_not_mutate(protected_app, invalid):
    client = protected_app.test_client()
    value = (
        token(protected_app.test_client()) if invalid == "another-session" else "forged"
    )
    token(client)
    response = client.post(
        "/api/timezone", json={"timezone": "UTC"}, headers={"X-CSRFToken": value}
    )
    assert response.status_code == 400
    with client.session_transaction() as session:
        assert "user_timezone" not in session


def test_expired_csrf_does_not_mutate(protected_app, monkeypatch):
    import time
    from itsdangerous import TimestampSigner

    now = int(time.time())
    monkeypatch.setitem(protected_app.config, 'WTF_CSRF_TIME_LIMIT', 60)
    monkeypatch.setattr(TimestampSigner, 'get_timestamp', lambda self: now)
    client = protected_app.test_client()
    value = token(client)
    now += 61

    response = client.post('/api/timezone', json={'timezone': 'UTC'},
                           headers={'X-CSRFToken': value})

    assert response.status_code == 400
    with client.session_transaction() as session:
        assert 'user_timezone' not in session
