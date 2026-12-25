"""CSRF enforcement, not merely the presence of a configuration flag."""

import re
from unittest.mock import patch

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


def test_every_config_keeps_a_token_valid_for_its_session():
    from config import DevelopmentConfig, ProductionConfig, TestingConfig

    assert [c.WTF_CSRF_TIME_LIMIT for c in (DevelopmentConfig, TestingConfig, ProductionConfig)] == [None] * 3


def test_a_token_older_than_an_hour_is_accepted_in_its_session(protected_app, monkeypatch):
    import time
    from itsdangerous import TimestampSigner

    now = int(time.time())
    monkeypatch.setattr(TimestampSigner, 'get_timestamp', lambda self: now)
    client = protected_app.test_client()
    value = token(client)
    now += 2 * 3600

    response = client.post('/api/timezone', json={'timezone': 'UTC'}, headers={'X-CSRFToken': value})

    assert response.status_code == 200
    with client.session_transaction() as session:
        assert session['user_timezone'] == 'UTC'


def test_a_token_from_before_logout_is_rejected(protected_app):
    client = protected_app.test_client()
    value = token(client)
    client.get('/logout')

    response = client.post('/api/timezone', json={'timezone': 'UTC'}, headers={'X-CSRFToken': value})

    assert response.status_code == 400
    with client.session_transaction() as session:
        assert 'user_timezone' not in session


@pytest.mark.parametrize('bad', ['expired', 'missing', 'forged'])
def test_login_with_a_bad_token_is_rejected_but_shows_the_form(protected_app, confirmed_user, monkeypatch, bad):
    import time
    from itsdangerous import TimestampSigner

    now = int(time.time())
    monkeypatch.setitem(protected_app.config, 'WTF_CSRF_TIME_LIMIT', 60)  # tokens expire only when a limit is set
    monkeypatch.setattr(TimestampSigner, 'get_timestamp', lambda self: now)
    client = protected_app.test_client()
    data = {'email': confirmed_user.email, 'password': 'ConfirmedPass123!'}
    if bad != 'missing':
        data['csrf_token'] = token(client) if bad == 'expired' else 'forged'
    now += 61

    response = client.post('/login', data=data)

    assert response.status_code == 400
    page = response.get_data(as_text=True)
    assert 'id="loginForm"' in page and 'Não foi possível entrar no momento. Tente novamente.' in page
    assert confirmed_user.email in page and data['password'] not in page
    with client.session_transaction() as session:
        assert 'user_email' not in session


@pytest.mark.parametrize('session_lost', [False, True])
@pytest.mark.parametrize('password', ['ConfirmedPass123!', 'wrong password'])
def test_a_refreshed_token_gives_a_normal_login_attempt_days_later(protected_app, confirmed_user, monkeypatch,
                                                                  session_lost, password):
    import time
    from itsdangerous import TimestampSigner

    now = int(time.time())
    monkeypatch.setattr(TimestampSigner, 'get_timestamp', lambda self: now)
    client = protected_app.test_client()
    token(client)
    now += 3 * 24 * 3600
    if session_lost:
        client.delete_cookie(protected_app.config['SESSION_COOKIE_NAME'], domain='localhost.localdomain')

    # The fixture's app context would otherwise cache the old token in `g`; real requests each have their own.
    with protected_app.app_context():
        refreshed = client.get('/csrf-token')
    assert refreshed.headers['Cache-Control'] == 'no-store'
    with protected_app.app_context():
        response = client.post('/login', data={'email': confirmed_user.email, 'password': password,
                                               'csrf_token': refreshed.json['csrf_token']})

    with client.session_transaction() as session:
        if password == 'ConfirmedPass123!':
            assert response.status_code == 302 and session['user_email'] == confirmed_user.email
        else:
            assert response.status_code == 200 and 'user_email' not in session
            assert 'E-mail ou senha inválidos' in response.get_data(as_text=True)


def test_login_rejects_missing_and_forged_tokens_and_accepts_the_refreshed_one(protected_app, confirmed_user):
    """What the page's token refresh relies on: missing or forged tokens are refused, and the refreshed one is accepted."""
    credentials = {"email": "confirmed@example.com", "password": "ConfirmedPass123!"}
    client = protected_app.test_client()
    token(client)
    for data in (credentials, {**credentials, "csrf_token": "forged"}):
        response = client.post("/login", data=data)
        assert response.status_code == 400
        with client.session_transaction() as session:
            assert "user_id" not in session
    # A token issued to another, independent session is refused here too. (The test application context outlives
    # requests and Flask-WTF caches the token on it, so it is dropped between the two sessions: in production every
    # request has its own context.)
    from flask import g
    g.pop("csrf_token", None)
    other = token(protected_app.test_client())
    g.pop("csrf_token", None)
    assert other != token(client)
    assert client.post("/login", data={**credentials, "csrf_token": other}).status_code == 400
    # The endpoint the page calls before submitting hands out a token this session accepts.
    fresh = client.get("/csrf-token")
    assert fresh.status_code == 200 and fresh.headers["Cache-Control"] == "no-store"
    response = client.post("/login", data={**credentials, "csrf_token": fresh.json["csrf_token"]})
    assert response.status_code == 302
    with client.session_transaction() as session:
        assert session["user_id"] == confirmed_user.id


SIGN_IN_MESSAGE = 'Por favor, faça login para acessar esta página.'
NAVIGATION = {'Sec-Fetch-Mode': 'navigate', 'Accept': 'text/html,application/xhtml+xml'}


def post_rules(app, blueprints):
    return [rule for rule in app.url_map.iter_rules()
            if 'POST' in rule.methods and rule.endpoint.split('.')[0] in blueprints]


def rule_url(app, rule):
    values = {name: 1 if type(converter).__name__ == 'IntegerConverter' else 'x'
              for name, converter in rule._converters.items()}
    with app.test_request_context():
        return rule.build(values)[1]


def test_every_post_route_of_the_sign_in_blueprints_refuses_a_signed_out_user(app):
    """With CSRF off, so each route's own guard answers: the redirect to login is only right where sign-in is required."""
    from app.error_handlers import SIGN_IN_BLUEPRINTS

    rules = post_rules(app, SIGN_IN_BLUEPRINTS)
    assert {rule.endpoint.split('.')[0] for rule in rules} == SIGN_IN_BLUEPRINTS
    unguarded = []
    for rule in rules:
        client = app.test_client()
        response = client.post(rule_url(app, rule))
        with client.session_transaction() as session:
            messages = [message for _, message in session.get('_flashes', [])]
        if not (response.status_code == 401
                or (response.status_code == 302 and response.location == '/login')
                or (rule.endpoint == 'results.delete_result' and messages == ['Usuário não autenticado'])):
            unguarded.append((rule.endpoint, response.status_code, response.location))
    assert unguarded == []


def test_a_page_form_sent_without_a_session_goes_to_login_once(protected_app):
    """Every route, with a destination in the query string that must be ignored."""
    from app.error_handlers import SIGN_IN_BLUEPRINTS

    for rule in post_rules(protected_app, SIGN_IN_BLUEPRINTS):
        client = protected_app.test_client()
        response = client.post(rule_url(protected_app, rule) + '?next=https://example.org/', data={'csrf_token': 'old'},
                               headers={**NAVIGATION, 'Referer': 'https://example.org/'})
        assert (response.status_code, response.location) == (303, '/login'), rule.endpoint
    page = client.get(response.location)
    assert page.status_code == 200 and page.get_data(as_text=True).count(SIGN_IN_MESSAGE) == 1


@pytest.mark.parametrize('headers', [
    {'Sec-Fetch-Mode': 'cors', 'Accept': '*/*'},
    {'Sec-Fetch-Mode': 'same-origin', 'Accept': 'text/html'},
    {'Sec-Fetch-Mode': 'cors', 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest'},
    {'Accept': 'text/html,application/xhtml+xml'},
])
@pytest.mark.parametrize('path', ['/admin/delete-patient/1', '/resultados/x/enviar-email'])
def test_a_script_request_without_a_session_keeps_the_error_answer(protected_app, path, headers):
    response = protected_app.test_client().post(path, headers={**headers, 'X-CSRFToken': 'old'})

    assert response.status_code == 400 and 'Location' not in response.headers


def test_public_and_api_requests_without_a_session_are_never_sent_to_login(protected_app):
    from app.error_handlers import SIGN_IN_BLUEPRINTS

    blueprints = set(protected_app.blueprints) - SIGN_IN_BLUEPRINTS
    rules = post_rules(protected_app, blueprints)
    assert {'form1', 'shared_results', 'auth'} <= {rule.endpoint.split('.')[0] for rule in rules}
    for rule in rules:
        response = protected_app.test_client().post(
            rule_url(protected_app, rule) + '?token=abc&prof=1', data={'csrf_token': 'old'}, headers=NAVIGATION)
        assert response.status_code == 400 and 'Location' not in response.headers, rule.endpoint
    response = protected_app.test_client().post('/api/timezone', json={'timezone': 'UTC'},
                                                headers={**NAVIGATION, 'X-CSRFToken': 'old'})
    assert response.status_code == 400 and response.json['error'] == 'Bad request'


@pytest.mark.parametrize('case', ['no token', 'forged with a live session', 'signed in without a secret'])
def test_other_csrf_failures_on_a_signed_in_page_keep_the_error_page(protected_app, admin_user, case):
    client = protected_app.test_client()
    if case == 'forged with a live session':
        token(client)
    elif case == 'signed in without a secret':
        with client.session_transaction() as session:
            session['user_id'] = admin_user.id
    data = {} if case == 'no token' else {'csrf_token': 'forged'}

    response = client.post('/admin/security/update-setting', data=data, headers=NAVIGATION)

    assert response.status_code == 400 and 'Location' not in response.headers


def test_the_resend_confirmation_button_on_the_login_page_works(protected_app, unconfirmed_user):
    client = protected_app.test_client()
    page = client.post('/login', data={'email': unconfirmed_user.email, 'password': 'UnconfirmedPass123!', 'csrf_token': token(client)})
    form = re.search(r'<form action="/reenviar-confirmacao".*?</form>', page.get_data(as_text=True), re.S).group(0)
    fields = dict(re.findall(r'name="([^"]+)" value="([^"]*)"', form))
    with patch('app.services.auth_service.send_confirmation_email') as send:
        response = client.post('/reenviar-confirmacao', data=fields)
    assert response.location == '/login'
    send.assert_called_once()
