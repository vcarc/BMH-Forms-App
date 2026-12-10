"""Protection that does not depend on remembering it: every route is checked against the rule, so a new route cannot quietly miss it."""
import functools
import re
import uuid

import pytest

# Routes a person without an account may legitimately be served (the rest must send them to sign in, or refuse them).
PUBLIC = {
    'auth.login', 'auth.criar_conta', 'auth.forgot_password', 'auth.reset_password', 'auth.redefinir_senha',
    'auth.verificar_cpf', 'auth.verificar_email', 'auth.verificar_nome', 'auth.verificar_senha', 'auth.csrf_token',
    'legal.privacidade', 'legal.termos_uso', 'health_check', 'debug_proxy_scheme', 'set_timezone',
}
STATE_CHANGING = {'POST', 'PUT', 'PATCH', 'DELETE'}


def sample_values(rule):
    values = {}
    for name in rule.arguments:
        kind = rule._converters[name].__class__.__name__
        values[name] = 1 if kind == 'IntegerConverter' else str(uuid.uuid4()) if kind == 'UUIDConverter' else 'x'
    return values


def requests_for(app, methods=None):
    for rule in app.url_map.iter_rules():
        if rule.endpoint == 'static':
            continue
        path = rule.build(sample_values(rule))[1]
        for method in sorted(rule.methods - {'HEAD', 'OPTIONS'}):
            if methods is None or method in methods:
                yield rule.endpoint, method, path


def test_only_the_intended_public_routes_answer_a_visitor_who_has_not_signed_in(app, client):
    served = sorted({(endpoint, method) for endpoint, method, path in requests_for(app)
                     if endpoint not in PUBLIC and client.open(path, method=method).status_code not in (302, 400, 401, 403, 404, 405)})
    assert not served, f'these routes serve an anonymous visitor: {served}'


def test_a_public_route_is_never_one_that_answers_with_private_data(app, client):
    """The few routes in PUBLIC must stay among the ones people expect: pages for signing in, legal text, health and the checks used while registering."""
    assert {endpoint.split('.')[0] for endpoint in PUBLIC} <= {'auth', 'legal', 'health_check', 'debug_proxy_scheme', 'set_timezone'}


@pytest.fixture
def csrf_app(app, monkeypatch):
    """The real application with the real CSRF protection on. A client gets its token from the real login page first; then each view is replaced by a marker,
    so only CSRF can stand between a request and it."""
    monkeypatch.setitem(app.config, 'WTF_CSRF_ENABLED', True)
    client = app.test_client()
    page = client.get('/login')
    assert page.status_code == 200
    app.csrf_client, app.csrf_token = client, re.search(rb'name="csrf-token" content="([^"]+)"', page.data).group(1).decode()
    reached = []

    def marker(endpoint, original):
        # Same module and name as the real view, which is how CSRFProtect recognises an exempted one.
        @functools.wraps(original)
        def view(*args, **kwargs):
            reached.append(endpoint)
            return 'reached', 200
        return view

    for endpoint, original in list(app.view_functions.items()):
        if endpoint != 'static':
            monkeypatch.setitem(app.view_functions, endpoint, marker(endpoint, original))
    app.reached = reached
    return app


def test_no_view_or_blueprint_is_exempt_from_csrf_protection(app):
    from app.extensions import csrf
    assert not csrf._exempt_views and not csrf._exempt_blueprints


def test_every_state_changing_route_is_refused_by_csrf_protection_itself_without_a_valid_token(csrf_app):
    client = csrf_app.csrf_client  # signed to a session that has a token, but sends none
    unprotected = []
    checked = 0
    for endpoint, method, path in requests_for(csrf_app, STATE_CHANGING):
        checked += 1
        for headers in ({}, {'X-CSRFToken': 'forged-token'}):
            csrf_app.reached.clear()
            response = client.open(path, method=method, headers=headers)
            if csrf_app.reached or response.status_code != 400:
                unprotected.append((endpoint, method, bool(headers), response.status_code))
    assert checked > 40
    assert not unprotected, f'reached the view without CSRF protection: {unprotected}'


def test_the_same_requests_reach_their_views_with_a_valid_token_so_the_refusal_above_is_the_protection(csrf_app):
    client, rejected = csrf_app.csrf_client, []
    for endpoint, method, path in requests_for(csrf_app, STATE_CHANGING):
        csrf_app.reached.clear()
        response = client.open(path, method=method, headers={'X-CSRFToken': csrf_app.csrf_token})
        if csrf_app.reached != [endpoint] or response.status_code != 200:
            rejected.append((endpoint, method, response.status_code))
    assert not rejected, rejected


def test_a_signed_in_professional_is_turned_away_from_every_administrator_route(app, authenticated_client):
    """The administrator pages and actions are found from the route table, so a new one cannot miss the check."""
    served = []
    checked = 0
    for endpoint, method, path in requests_for(app):
        if not endpoint.startswith('admin.'):
            continue
        checked += 1
        response = authenticated_client.open(path, method=method)
        if response.status_code != 302 or response.location.startswith('/admin'):
            served.append((endpoint, method, response.status_code))
    assert checked > 30
    assert not served, f'a professional who is not an administrator was served: {served}'
