"""Administrator cache clearing: supported targets only, everything else is refused without touching the cache."""
import re
from unittest.mock import patch

import pytest

SUPPORTED_COMPONENTS = ['members', 'patients', 'form_questions', 'form_status', 'completed_results',
                        'generated_pdfs', 'dashboard_stats', 'auth_sessions']
SUPPORTED_URLS = ['/dashboard', '/admin/database-manager', '/formulario', '/resultados', '/avaliacoes']
CLEARED = 'app.services.cache_management_service.cache'


@pytest.mark.parametrize('component', SUPPORTED_COMPONENTS)
def test_every_supported_component_is_still_cleared(admin_client, component):
    with patch(CLEARED) as cache, patch('app.services.cache_management_service.CacheManagementService.clear_pdf_caches'):
        response = admin_client.post(f'/admin/cache/clear/component/{component}')
    assert response.status_code == 200 and response.json['success'] is True
    cache.clear.assert_not_called()                        # a targeted clear never empties the whole cache


@pytest.mark.parametrize('url', SUPPORTED_URLS)
def test_every_supported_page_is_still_cleared(admin_client, url):
    with patch(CLEARED) as cache:
        response = admin_client.post(f'/admin/cache/clear/url{url}')
    assert response.status_code == 200 and response.json['success'] is True
    cache.clear.assert_not_called()


@pytest.mark.parametrize('component', ['unknown_component', 'MEMBERS', 'members ', 'all', '..', 'members%00', 'a' * 300])
def test_an_unsupported_component_is_a_400_and_clears_nothing(admin_client, component):
    with patch(CLEARED) as cache:
        response = admin_client.post(f'/admin/cache/clear/component/{component}')
    assert response.status_code == 400
    assert response.json == {'success': False, 'message': 'Componente de cache não suportado.'}
    cache.clear.assert_not_called()
    cache.delete.assert_not_called()


@pytest.mark.parametrize('url', ['/nao-existe', '/admin/../etc', '/dashboardx', '/admin', 'sem-barra'])
def test_an_unsupported_page_is_a_400_and_clears_nothing(admin_client, url):
    with patch(CLEARED) as cache:
        response = admin_client.post('/admin/cache/clear/url/' + url.lstrip('/') if url.startswith('sem') else f'/admin/cache/clear/url{url}')
    assert response.status_code == 400
    assert response.json == {'success': False, 'message': 'Página de cache não suportada.'}
    cache.clear.assert_not_called()


def test_clear_all_remains_the_one_explicit_way_to_empty_everything(admin_client):
    with patch(CLEARED) as cache:
        response = admin_client.post('/admin/cache/clear/all')
    assert response.status_code == 200 and response.json['success'] is True
    cache.clear.assert_called_once()


def test_stats_still_answer(admin_client):
    assert admin_client.get('/admin/cache/stats').status_code == 200


@pytest.mark.parametrize('path', ['/admin/cache/clear/component/unknown_component', '/admin/cache/clear/url/nao-existe',
                                  '/admin/cache/clear/component/members', '/admin/cache/clear/all'])
@pytest.mark.parametrize('who', ['anonymous', 'professional'])
def test_only_administrators_can_clear_anything(client, authenticated_client, who, path):
    caller = client if who == 'anonymous' else authenticated_client
    with patch(CLEARED) as cache:
        response = caller.post(path)
    assert response.status_code in (302, 401, 403)
    cache.clear.assert_not_called()
    cache.delete.assert_not_called()


@pytest.mark.parametrize('legacy', ['members', 'patients', 'dashboard', 'forms', 'results', 'admin', 'auth'])
def test_the_unused_legacy_clear_routes_are_gone(admin_client, legacy):
    with patch(CLEARED) as cache:
        assert admin_client.post(f'/admin/cache/clear/{legacy}').status_code == 404
    cache.clear.assert_not_called()


def test_clearing_needs_a_valid_csrf_token(app, admin_user, monkeypatch):
    monkeypatch.setitem(app.config, 'WTF_CSRF_ENABLED', True)
    client = app.test_client()
    page = client.get('/login')
    token = re.search(rb'name="csrf-token" content="([^"]+)"', page.data).group(1).decode()
    with client.session_transaction() as session:
        session.update(user_email=admin_user.email, user_id=admin_user.id, is_admin=True)
    with patch(CLEARED) as cache:
        assert client.post('/admin/cache/clear/component/members').status_code == 400
        cache.delete.assert_not_called()
        assert client.post('/admin/cache/clear/component/members', headers={'X-CSRFToken': token}).status_code == 200


def test_a_failing_stats_request_gives_the_administrator_a_safe_message_not_the_internal_error(admin_client):
    secret = 'redis://bmh:very-secret-password@internal-host:6379/0 refused'
    with patch('app.services.cache_management_service.CacheManagementService.get_cache_stats',
               side_effect=RuntimeError(secret)):
        response = admin_client.get('/admin/cache/stats')
    assert response.status_code == 500
    assert response.json['success'] is False
    assert 'very-secret-password' not in response.get_data(as_text=True)
    assert 'internal-host' not in response.get_data(as_text=True)


def test_every_cache_url_has_exactly_one_handler(app):
    """A second, shadowed handler for the same URL is dead code that can disagree with the live one."""
    from collections import Counter
    rules = Counter((rule.rule, tuple(sorted(rule.methods - {'HEAD', 'OPTIONS'})))
                    for rule in app.url_map.iter_rules() if rule.rule.startswith('/admin/cache'))
    assert rules and max(rules.values()) == 1, rules
