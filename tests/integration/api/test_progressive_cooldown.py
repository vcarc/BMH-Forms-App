"""Progressive cooldowns over the HTTP routes: tiers relative to the free attempts, the one-hour inactivity reset,
the scheduled cleanup, resets, forgot-password warnings and rows written by earlier versions."""

import re
from datetime import datetime, timedelta, timezone
from html import unescape
from uuid import uuid4

import pytest

from app.blueprints.auth.utils import (
    RATE_LIMIT_CONFIGS,
    delay_for_failure,
    get_login_attempts_db,
    get_reset_attempts_db,
)
from app.extensions import db
from app.models import SecurityAttempt, SecuritySettings, User
from app.services.time_service import TimeService

PASSWORD = 'Cooldown-Pass-123!'
CONFIRMATION = 'Se um usuário com este email existir, um link de redefinição será enviado.'


@pytest.fixture
def clock(monkeypatch):
    now = [datetime(2026, 1, 15, 12, tzinfo=timezone.utc)]
    monkeypatch.setattr(TimeService, 'get_current_utc', staticmethod(lambda: now[0]))

    class Clock:
        def advance(self, **delta):
            now[0] += timedelta(**delta)

        @property
        def now(self):
            return now[0]
    return Clock()


@pytest.fixture
def settings(app_context):
    def store(attempt_type, **fields):
        SecuritySettings.set_setting(f'rate_limit_{attempt_type}', fields, 'json')
    yield store
    SecuritySettings.query.filter(SecuritySettings.setting_key.like('rate_limit_%')).delete(synchronize_session=False)
    db.session.commit()


@pytest.fixture
def account(app_context):
    user = User(email=f'cooldown-{uuid4().hex}@example.test', cpf=uuid4().hex[:11], full_name='Cooldown User',
                is_confirmed=True)
    user.set_password(PASSWORD)
    db.session.add(user)
    db.session.commit()
    return user


def flashes(response):
    html = response.get_data(as_text=True)
    return [' '.join(unescape(re.sub(r'<[^>]+>', ' ', text)).split())
            for text in re.findall(r'<div class="flash-message[^>]*>(.*?)</div>', html, re.S)]


def login(client, email, password='wrong-password'):
    return client.post('/login', data={'email': email, 'password': password})


def fail_after_cooldown(client, clock, email, check):
    """One wrong password once any cooldown has ended; returns the cooldown that failure started (minutes)."""
    state = check(email)
    if state['is_in_cooldown']:
        clock.advance(minutes=state['remaining_minutes'], seconds=state['remaining_seconds'] + 1)
    login(client, email)
    state = check(email)
    return state['delay_minutes'] if state['is_in_cooldown'] else 0


def expected_tiers(free, delays, count):
    return [0] * free + [delays[0]] * 5 + [delays[1]] * 10 + [delays[2]] * (count - free - 15)


@pytest.mark.parametrize('free, schedule', [
    (4, {'5': 1, '6': 3, '7': 10}),
    (6, {'5': 2, '6': 4, '7': 8}),
    (20, {'5': 1, '6': 3, '7': 10}),
])
def test_login_cooldowns_follow_the_tiers_relative_to_the_free_attempts(client, clock, settings, account, free, schedule):
    settings('login', free_attempts=free, delay_schedule=schedule, captcha_threshold=5)
    count = free + 17
    actual = [fail_after_cooldown(client, clock, account.email, get_login_attempts_db) for _ in range(count)]
    assert actual == expected_tiers(free, list(schedule.values()), count)
    # Every failure was recorded once; none of the waiting was recorded.
    assert SecurityAttempt.query.filter_by(email=account.email, attempt_type='login').count() == count


@pytest.mark.parametrize('free', [0, 3])
def test_forgot_password_cooldowns_follow_the_same_tiers(client, clock, settings, free):
    settings('forgot_password', free_attempts=free, delay_schedule={'1': 2, '2': 5, '3': 9}, captcha_threshold=2)
    email = f'reset-{uuid4().hex}@example.test'
    delays = []
    for _ in range(free + 17):
        state = get_reset_attempts_db(email)
        if state['is_in_cooldown']:
            clock.advance(minutes=state['remaining_minutes'], seconds=state['remaining_seconds'] + 1)
        assert client.post('/esqueci-senha', data={'email': email}).status_code == 200
        state = get_reset_attempts_db(email)
        delays.append(state['delay_minutes'] if state['is_in_cooldown'] else 0)
    assert delays == expected_tiers(free, [2, 5, 9], free + 17)


def test_login_and_forgot_password_keep_independent_histories(client, clock, account):
    for _ in range(5):
        login(client, account.email)
    assert get_login_attempts_db(account.email)['is_in_cooldown'] is True
    assert get_reset_attempts_db(account.email)['attempts_count'] == 0
    client.post('/esqueci-senha', data={'email': account.email})
    assert get_login_attempts_db(account.email)['attempts_count'] == 5
    assert get_reset_attempts_db(account.email)['attempts_count'] == 1


def test_wrong_passwords_during_a_cooldown_neither_count_nor_extend_it(client, clock, account):
    for _ in range(5):
        login(client, account.email)
    before = get_login_attempts_db(account.email)
    clock.advance(seconds=20)
    response = login(client, account.email)
    assert 'Muitas tentativas' in ' '.join(flashes(response))
    assert SecurityAttempt.query.filter_by(email=account.email).count() == 5
    after = get_login_attempts_db(account.email)
    assert (after['remaining_minutes'] * 60 + after['remaining_seconds']) == \
        (before['remaining_minutes'] * 60 + before['remaining_seconds']) - 20


def test_a_right_password_after_the_cooldown_signs_in_and_clears_only_the_login_history(client, clock, account):
    for _ in range(6):
        fail_after_cooldown(client, clock, account.email, get_login_attempts_db)
    client.post('/esqueci-senha', data={'email': account.email})
    clock.advance(minutes=2)
    response = login(client, account.email, PASSWORD)
    assert response.status_code == 302
    assert get_login_attempts_db(account.email)['attempts_count'] == 0
    assert get_reset_attempts_db(account.email)['attempts_count'] == 1
    # A new history starts from the free attempts.
    client.get('/logout')
    assert 'Restam 4 tentativas' in ' '.join(flashes(login(client, account.email)))


def test_the_history_resets_after_an_hour_without_a_recorded_failure(client, clock, account):
    for _ in range(12):
        fail_after_cooldown(client, clock, account.email, get_login_attempts_db)
    assert get_login_attempts_db(account.email)['attempts_count'] == 12
    clock.advance(minutes=59)
    assert get_login_attempts_db(account.email)['attempts_count'] == 12
    clock.advance(minutes=2)
    assert get_login_attempts_db(account.email)['attempts_count'] == 0
    response = login(client, account.email)
    assert 'Restam 4 tentativas' in ' '.join(flashes(response))
    assert get_login_attempts_db(account.email)['attempts_count'] == 1


def test_persistent_failures_keep_the_top_tier_for_more_than_an_hour(client, clock, account):
    for _ in range(21):
        fail_after_cooldown(client, clock, account.email, get_login_attempts_db)
    started = SecurityAttempt.query.filter_by(email=account.email).order_by(SecurityAttempt.attempted_at).first().attempted_at
    for _ in range(12):
        assert fail_after_cooldown(client, clock, account.email, get_login_attempts_db) == 10
    assert clock.now.replace(tzinfo=None) - started > timedelta(hours=2)
    # Neither the current nor the previous scheduled cleanup rule may shorten a history that is still going on.
    assert SecurityAttempt.cleanup_old_attempts(hours_to_keep=1) == 0
    assert get_login_attempts_db(account.email)['attempts_count'] == 33


def test_cleanup_removes_only_ended_histories_per_email_and_type(app_context, clock):
    ended, active = (f'{name}-{uuid4().hex}@example.test' for name in ('ended', 'active'))
    for email, attempt_type, minutes_ago in [(ended, 'login', 90), (ended, 'login', 70), (ended, 'forgot_password', 30),
                                             (active, 'login', 120), (active, 'login', 50)]:
        db.session.add(SecurityAttempt(email=email, attempt_type=attempt_type, attempt_count=1,
                                       attempted_at=(clock.now - timedelta(minutes=minutes_ago)).replace(tzinfo=None)))
    db.session.commit()
    assert SecurityAttempt.cleanup_old_attempts(hours_to_keep=1) == 2
    assert SecurityAttempt.query.filter_by(email=ended, attempt_type='login').count() == 0
    assert SecurityAttempt.query.filter_by(email=ended, attempt_type='forgot_password').count() == 1
    assert SecurityAttempt.query.filter_by(email=active).count() == 2
    # The row two hours old is behind a gap of more than an hour: it does not count.
    assert get_login_attempts_db(active)['attempts_count'] == 1


def test_rows_from_earlier_versions_count_by_position_not_by_stored_number(app_context, clock):
    email = f'legacy-{uuid4().hex}@example.test'
    # The previous numbering repeated 5 after each cooldown and could start a new history at a high number.
    for seconds_ago, number in [(400, 1), (390, 2), (380, 3), (370, 4), (360, 5), (240, 5), (120, 5), (20, 5)]:
        db.session.add(SecurityAttempt(email=email, attempt_type='login', attempt_count=number,
                                       attempted_at=(clock.now - timedelta(seconds=seconds_ago)).replace(tzinfo=None)))
    db.session.commit()
    state = get_login_attempts_db(email)
    assert state['attempts_count'] == 8
    assert state['is_in_cooldown'] is True
    assert (state['remaining_minutes'], state['remaining_seconds']) == (0, 40)

    stray = f'legacy-{uuid4().hex}@example.test'
    db.session.add(SecurityAttempt(email=stray, attempt_type='login', attempt_count=12,
                                   attempted_at=(clock.now - timedelta(seconds=10)).replace(tzinfo=None)))
    db.session.commit()
    assert get_login_attempts_db(stray)['is_in_cooldown'] is False


def test_the_previous_scheduler_cleanup_only_shortens_an_active_history(app_context, clock, client, account):
    for _ in range(25):  # about 100 minutes of failures
        fail_after_cooldown(client, clock, account.email, get_login_attempts_db)
    cutoff = (clock.now - timedelta(hours=1)).replace(tzinfo=None)
    # The rule of the previous release: every row older than an hour, one by one.
    SecurityAttempt.query.filter(SecurityAttempt.attempted_at < cutoff).delete()
    db.session.commit()
    remaining = SecurityAttempt.query.filter_by(email=account.email).count()
    state = get_login_attempts_db(account.email)
    assert state['attempts_count'] == remaining
    assert 0 < remaining < 25
    assert fail_after_cooldown(client, clock, account.email, get_login_attempts_db) == \
        delay_for_failure(remaining + 1, 4, {5: 1, 6: 3, 7: 10})


def test_administrator_unblock_clears_both_histories(admin_client, clock, account):
    for _ in range(7):
        fail_after_cooldown(admin_client, clock, account.email, get_login_attempts_db)
    admin_client.post('/esqueci-senha', data={'email': account.email})
    response = admin_client.post('/admin/security/clear-attempts', data={'email': account.email})
    assert response.status_code == 302
    assert SecurityAttempt.query.filter_by(email=account.email).count() == 0
    assert get_login_attempts_db(account.email)['requires_captcha'] is False


def forgot_password(client, email):
    response = client.post('/esqueci-senha', data={'email': email})
    assert response.status_code == 200
    return flashes(response)


@pytest.mark.parametrize('free', [0, 2])
def test_forgot_password_warns_before_each_longer_delay_whether_or_not_the_email_is_registered(client, clock, settings, account, free):
    settings('forgot_password', free_attempts=free, delay_schedule={'1': 1, '2': 4, '3': 12}, captcha_threshold=2)
    unknown = f'nobody-{uuid4().hex}@example.test'
    for email in (account.email, unknown):
        messages = {}
        for request_number in range(1, free + 18):
            state = get_reset_attempts_db(email)
            if state['is_in_cooldown']:
                clock.advance(minutes=state['remaining_minutes'], seconds=state['remaining_seconds'] + 1)
            shown = forgot_password(client, email)
            assert len(shown) == 1 and shown[0].startswith(CONFIRMATION)
            if shown[0] != CONFIRMATION:
                messages[request_number] = shown[0].removeprefix(CONFIRMATION).strip()
                # The warning names the delay this very request has just started.
                started = get_reset_attempts_db(email)
                assert started['is_in_cooldown'] and f"aguardar {started['delay_minutes']} minutos" in messages[request_number]
        assert messages == {
            free + 6: 'Atenção: Após esta tentativa, você precisará aguardar 4 minutos.',
            free + 16: 'Atenção: Após esta tentativa, você precisará aguardar 12 minutos.',
        }


def test_forgot_password_during_a_cooldown_shows_the_countdown_only(client, clock):
    email = f'reset-{uuid4().hex}@example.test'
    assert forgot_password(client, email) == [CONFIRMATION]
    clock.advance(seconds=30)
    shown = forgot_password(client, email)
    assert shown == ['Muitas tentativas. Aguarde antes de tentar novamente.']
    assert SecurityAttempt.query.filter_by(email=email).count() == 1


def panel_labels(admin_client):
    html = admin_client.get('/admin/seguranca?tab=settings').get_data(as_text=True)
    return [' '.join(label.split()) for label in re.findall(r'<span class="text-xs text-gray-500">([^<]*Tentativa[^<]*):</span>', html)]


def test_panel_labels_show_the_tier_ranges_from_the_free_attempts(admin_client, settings):
    assert panel_labels(admin_client) == ['Tentativas 5–9', 'Tentativas 10–19', 'Tentativas 20+',
                                          'Tentativas 1–5', 'Tentativas 6–15', 'Tentativas 16+']
    settings('login', free_attempts=6, delay_schedule={'5': 1, '6': 3}, captcha_threshold=5)
    assert panel_labels(admin_client)[:2] == ['Tentativas 7–11', 'Tentativas 12+']


def test_panel_explains_the_free_attempts_the_captcha_and_the_delays_of_each_flow(admin_client):
    html = admin_client.get('/admin/seguranca?tab=settings').get_data(as_text=True)
    sections = html[html.index('>Login</h4>'):].split('>Esqueci Minha Senha</h4>')
    pairs = [re.findall(r'<span class="text-sm text-gray-600[^"]*">([^<]+)</span>\s*<p class="text-xs text-gray-500 mt-1">([^<]+)</p>',
                        section)[:3] for section in sections]
    assert pairs == [
        [('Tentativas sem espera', 'Número de tentativas incorretas permitidas antes de iniciar o tempo de espera.'),
         ('CAPTCHA', 'A partir de qual tentativa será necessário validar o CAPTCHA.'),
         ('Tempos de espera progressivos', 'Tempo de espera entre tentativas após atingir o limite permitido.')],
        [('Tentativas sem espera', 'Número de solicitações adicionais permitidas sem espera após a primeira solicitação.'),
         ('CAPTCHA', 'A partir de qual solicitação será necessário validar o CAPTCHA.'),
         ('Tempos de espera progressivos', 'Tempo de espera entre solicitações após atingir o limite permitido.')],
    ]


def test_panel_shows_each_default_as_a_placeholder_beside_the_value_in_effect(admin_client, settings, app_context, monkeypatch):
    score = '0.7'
    monkeypatch.setitem(app_context.config, 'RECAPTCHA_MINIMUM_SCORE', float(score))
    settings('login', free_attempts=9, delay_schedule={'3': 21, '4': 22, '5': 23}, captcha_threshold=11)
    settings('forgot_password', free_attempts=3, delay_schedule={'1': 31, '2': 32}, captcha_threshold=12)
    html = admin_client.get('/admin/seguranca?tab=settings').get_data(as_text=True)
    inputs = re.findall(r'<input type="number"[^>]*>', html)
    assert all(' required' in ' '.join(field.split()) for field in inputs)
    fields = [(re.search(r' value="([^"]*)"', field).group(1), re.search(r'placeholder="([^"]*)"', field).group(1))
              for field in inputs]
    login_defaults, reset_defaults = RATE_LIMIT_CONFIGS['login'], RATE_LIMIT_CONFIGS['forgot_password']
    assert fields == [
        (score, score),
        ('9', str(login_defaults['free_attempts'])), ('11', str(login_defaults['captcha_threshold'])),
        *zip(('21', '22', '23'), map(str, login_defaults['delay_schedule'].values())),
        ('3', str(reset_defaults['free_attempts'])), ('12', str(reset_defaults['captcha_threshold'])),
        *zip(('31', '32'), map(str, reset_defaults['delay_schedule'].values())),
    ]
    assert f'Valor entre 0.0 e 1.0 (padrão: {score})' in html
    assert 'Para consultar o valor padrão de uma configuração, basta apagar o valor do campo. O valor padrão será exibido em cinza.' in html


def test_a_schedule_with_fewer_delays_repeats_its_last_one(client, clock, settings, account):
    settings('login', free_attempts=4, delay_schedule={'5': 2, '6': 6}, captcha_threshold=5)
    actual = [fail_after_cooldown(client, clock, account.email, get_login_attempts_db) for _ in range(21)]
    assert actual == [0] * 4 + [2] * 5 + [6] * 12


def test_a_schedule_with_more_delays_uses_the_first_second_and_last_as_the_panel_shows(client, admin_client, clock, settings, account):
    settings('login', free_attempts=4, delay_schedule={'5': 2, '6': 4, '7': 6, '8': 9}, captcha_threshold=5)
    assert panel_labels(admin_client)[:4] == ['Tentativas 5–9', 'Tentativas 10–19', 'Tentativa 7 (não utilizada)', 'Tentativas 20+']
    with client.session_transaction() as session:  # the same client: sign the administrator out
        session.clear()
    actual = [fail_after_cooldown(client, clock, account.email, get_login_attempts_db) for _ in range(21)]
    assert actual == [0] * 4 + [2] * 5 + [4] * 10 + [9] * 2


def test_saving_a_delay_accepts_only_the_attempts_already_in_the_schedule(admin_client, settings):
    form = {'setting_key': 'rate_limit_login', 'setting_type': 'json', 'delay_schedule_field': 'true', 'delay_minutes': '7'}
    admin_client.post('/admin/security/update-setting', data={**form, 'attempt_number': '8'})
    assert SecuritySettings.get_setting('rate_limit_login') is None
    admin_client.post('/admin/security/update-setting', data={**form, 'attempt_number': '6'})
    assert SecuritySettings.get_setting('rate_limit_login')['delay_schedule'] == {'5': 1, '6': 7, '7': 10}
