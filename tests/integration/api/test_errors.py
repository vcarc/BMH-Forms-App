"""Actual HTML/JSON error responses; no assertions that silently accept 500s."""
import pytest
from flask import abort


@pytest.mark.parametrize('status', [400, 403, 404, 429, 500, 502, 503])
def test_error_pages_return_their_declared_status(client, status):
    response = client.get(f'/errors/{status}')
    assert response.status_code == status
    assert response.mimetype == 'text/html'
    assert str(status) in response.get_data(as_text=True)


def test_unknown_error_page_is_not_found(client):
    assert client.get('/errors/999').status_code == 404


def test_api_not_found_is_json(client):
    response = client.get('/api/nonexistent')
    assert response.status_code == 404
    assert response.json['error'] == 'Not found'


@pytest.mark.parametrize('status', [400, 403, 429])
def test_api_errors_are_json(app, client, monkeypatch, status):
    def failing_view():
        abort(status)
    monkeypatch.setitem(app.view_functions, 'set_timezone', failing_view)
    response = client.post('/api/timezone', json={})
    assert response.status_code == status
    assert response.mimetype == 'application/json'
    assert 'error' in response.json


def test_internal_error_hides_exception_details(app, client, monkeypatch):
    def failing_view():
        raise RuntimeError('synthetic-sensitive-detail')
    monkeypatch.setitem(app.config, 'PROPAGATE_EXCEPTIONS', False)
    monkeypatch.setitem(app.view_functions, 'set_timezone', failing_view)
    response = client.post('/api/timezone', json={})
    assert response.status_code == 500
    assert response.mimetype == 'application/json'
    assert 'synthetic-sensitive-detail' not in response.get_data(as_text=True)
