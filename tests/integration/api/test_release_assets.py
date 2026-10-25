"""Each app container serves only its own release's static assets."""
import pytest

ASSET = 'js/pages/dashboard.js'


@pytest.fixture
def release_client(app, monkeypatch):
    monkeypatch.setitem(app.config, 'STATIC_FILE_VERSION', 'release-test')
    return app.test_client()


def test_current_release_assets_are_public_and_immutable(release_client):
    response = release_client.get(f'/static/releases/release-test/{ASSET}')
    assert response.status_code == 200
    assert response.cache_control.public
    assert response.cache_control.immutable
    assert response.cache_control.max_age == 31536000


def test_direct_container_requests_cannot_serve_another_release(release_client):
    assert release_client.get(f'/static/releases/older-release/{ASSET}').status_code == 404


def test_release_assets_cannot_escape_the_static_folder(release_client):
    response = release_client.get('/static/releases/release-test/../../../config.py')
    assert response.status_code == 404


def test_every_response_names_the_serving_release(release_client):
    health = release_client.get('/health')
    assert health.headers['X-BMH-Release'] == 'release-test'
    assert health.get_json()['version'] == 'release-test'
    assert release_client.get('/static/releases/missing/x.js').headers['X-BMH-Release'] == 'release-test'


def test_release_assets_are_exempt_from_the_default_daily_limit(app, release_client):
    assert app.config['RATELIMIT_DEFAULT'] == '1000 per day'
    statuses = {release_client.get(f'/static/releases/release-test/{ASSET}').status_code
                for _ in range(1001)}
    assert statuses == {200}


@pytest.mark.parametrize("versioned,expected", [(False, "/static/js/pages/login.js?v=release-test"), (True, "/static/releases/release-test/js/pages/login.js")])
def test_static_assets_retain_release_urls(app, monkeypatch, versioned, expected):
    monkeypatch.setenv("BMH_VERSIONED_ASSETS", str(versioned).lower())
    monkeypatch.setitem(app.config, "STATIC_FILE_VERSION", "release-test")
    with app.test_request_context():
        from flask import render_template_string
        assert render_template_string("{{ 'js/pages/login.js'|static_versioned }}") == expected
