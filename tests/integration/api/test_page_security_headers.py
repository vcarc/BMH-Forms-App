"""Inline scripts run only with the nonce of their own response, and browsers keep no copy of a person's results."""
import re
from pathlib import Path

import pytest

from tests.integration.api.test_results import completed_result  # noqa: F401  (the fixture)

TEMPLATES = Path(__file__).parents[3] / 'app/templates'


def script_policy(response):
    return re.search(r'script-src ([^;]+)', response.headers['Content-Security-Policy']).group(1)


@pytest.mark.parametrize('path', ['/login', '/criar-conta', '/errors/404', '/missing'])
def test_every_page_allows_only_its_own_scripts(app, path):
    def get():
        with app.app_context():  # the fixtures' context would be shared by both requests, unlike on a server
            return app.test_client().get(path)

    first, second = get(), get()
    nonces = [re.search(r"'nonce-([^']+)'", script_policy(response)).group(1) for response in (first, second)]
    assert nonces[0] != nonces[1]
    assert 'unsafe' not in script_policy(first)
    page = first.get_data(as_text=True)
    assert set(re.findall(r'<script[^>]* nonce="([^"]*)"', page)) == {nonces[0]}


def test_templates_and_scripts_have_no_code_the_policy_would_block():
    for template in TEMPLATES.rglob('*.html'):
        for tag in re.findall(r'<script\b[^>]*>', template.read_text()):
            assert ' src=' in tag or 'nonce="{{ csp_nonce() }}"' in tag or 'type="application/json"' in tag, (template, tag)
    for source in [*TEMPLATES.rglob('*.html'), *(TEMPLATES.parent / 'static/js').rglob('*.js')]:
        assert not re.search(r'<[^>]*\son[a-z]+=["\']', source.read_text()), source


def test_results_are_not_stored_by_the_browser(authenticated_client, completed_result):
    response = authenticated_client.get(f'/resultados/{completed_result.short_id}')
    assert response.status_code == 200
    assert response.headers['Cache-Control'] == 'private, no-store'
    assert 'Cache-Control' not in authenticated_client.get('/home/').headers
