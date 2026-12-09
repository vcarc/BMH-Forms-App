"""Failures reach the user as plain messages, without SQL or values, and flashed values are escaped."""

from unittest.mock import patch

import pytest
from flask import url_for
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.blueprints.forms.responses import DISPLAY_MESSAGES, ResponseHelper
from app.extensions import db
from app.logging_config import UNEXPECTED_ERROR, describe_error
from app.models import CVSMember, Patient, User
from app.services.admin_service import AdminService
from app.services.form_status_service import FORMS_NOT_CREATED, FormStatusService
from app.services.security_management_service import SecurityManagementService

SECRET = 'secret-value@example.test'


def database_down(*args, **kwargs):
    raise OperationalError('INSERT INTO user VALUES (%s)', (SECRET,), Exception(2013, f'Lost connection {SECRET}'))


def fail_first_commit():
    """Only the operation's own commit fails; the session store commits through the same session afterwards."""
    commit, calls = db.session.commit, []

    def once(*args, **kwargs):
        if not calls:
            calls.append(1)
            database_down()
        return commit(*args, **kwargs)

    return patch.object(db.session, 'commit', once)


def member(**changes):
    return {'full_name': 'Person Name', 'cpf': '529.982.247-25', 'email': SECRET, **changes}


@pytest.mark.parametrize('cvs', [False, True])
def test_duplicate_cpf_has_its_own_message_and_changes_nothing(app_context, caplog, cvs):
    assert AdminService().add_member(member(email='', is_cvs_member=cvs))[0]
    counts = User.query.count(), CVSMember.query.count()

    result = AdminService().add_member(member(is_cvs_member=cvs))

    assert result == (False, 'Já existe um usuário cadastrado com este CPF.')
    assert (User.query.count(), CVSMember.query.count()) == counts
    assert SECRET not in caplog.text and 'IntegrityError' in caplog.text


@pytest.mark.parametrize('call,message', [
    (lambda: AdminService().add_member(member()), 'Não foi possível adicionar o usuário. Tente novamente.'),
    (lambda: SecurityManagementService().update_security_setting('key', 1),
     'Não foi possível atualizar a configuração. Tente novamente.'),
])
def test_database_failures_show_neither_sql_nor_values(app_context, call, message):
    with patch.object(db.session, 'commit', database_down):
        result = call()

    assert result == (False, message)


def test_form_creation_failure_returns_the_fixed_message(app_context, confirmed_user):
    with patch.object(db.session, 'commit', database_down):
        result = FormStatusService().create_forms_for_professional(confirmed_user.id, ['form1'])

    assert result == (False, [], FORMS_NOT_CREATED)


def test_sql_parameters_are_hidden_from_exception_text(app_context):
    with pytest.raises(OperationalError) as raised:
        db.session.execute(text('SELECT * FROM no_such_table WHERE value = :value'), {'value': SECRET})
    db.session.rollback()

    assert 'parameters hidden' in str(raised.value) and SECRET not in str(raised.value)


def test_a_flashed_name_cannot_inject_markup(admin_client):
    payload = '<img src=x onerror=alert(1)>'
    response = admin_client.post('/admin/adicionar-membro', data={'full_name': payload, 'cpf': '529.982.247-25'},
                                 follow_redirects=True)

    page = response.get_data(as_text=True)
    assert 'adicionado com sucesso' in page
    assert payload not in page and '&lt;img src=x' in page


def test_the_login_links_are_still_links(client, confirmed_user):
    page = client.post('/login', data={'email': confirmed_user.email, 'password': 'wrong'}).get_data(as_text=True)

    assert 'class="hover:underline">Esqueceu sua senha?</a>' in page
    assert 'class="hover:underline">Crie sua conta.</a>' in page


def test_the_resend_confirmation_button_is_still_a_form(client, unconfirmed_user):
    page = client.post('/login', data={'email': unconfirmed_user.email,
                                       'password': 'UnconfirmedPass123!'}).get_data(as_text=True)

    assert 'action="/reenviar-confirmacao" method="POST"' in page
    assert f'name="email" value="{unconfirmed_user.email}"' in page


def test_patient_registration_failure_in_the_route(authenticated_client, caplog):
    with fail_first_commit():
        response = authenticated_client.post('/avaliacoes/', data={
            'form_type': 'new_patient', 'patient_email': SECRET, 'patient_name': 'New Patient', 'forms': ['form1']})

    assert response.status_code == 302
    with authenticated_client.session_transaction() as session:
        assert [tuple(item) for item in session['_flashes']] == [('error', 'Não foi possível cadastrar o paciente. Tente novamente.')]


def test_result_email_and_share_link_failures_in_the_routes(authenticated_client, sample_form_result, caplog):
    sample_form_result.generate_share_id()
    db.session.commit()
    short_id = sample_form_result.short_id

    with patch('app.blueprints.results.utils.send_result_email_with_pdf', database_down):
        sent = authenticated_client.post(f'/resultados/{short_id}/enviar-email',
                                         json={'email': SECRET, 'force_resend': True})
    with fail_first_commit():
        link = authenticated_client.post(f'/resultados/regenerate-share-token/{short_id}')

    assert (sent.status_code, sent.json) == (500, {'success': False,
                                                   'error': 'Não foi possível enviar o e-mail. Tente novamente.'})
    assert (link.status_code, link.json) == (500, {'success': False,
                                                   'error': 'Não foi possível gerar um novo link. Tente novamente.'})
    assert SECRET not in caplog.text


ADMIN_FAILURES = [
    # method, URL, what fails, the message the screen gets
    ('get', '/admin/scheduler/health', 'app.services.scheduler_service.get_scheduler_monitor_data',
     'Não foi possível obter o status do agendador. Tente novamente.'),
    ('get', '/admin/data-integrity/validate', 'app.services.admin_service.AdminService.get_data_integrity_report',
     'Não foi possível validar a integridade dos dados. Tente novamente.'),
    ('post', '/admin/data-integrity/repair', 'app.services.admin_service.AdminService.repair_data_inconsistencies',
     'Não foi possível reparar as inconsistências. Tente novamente.'),
]


@pytest.mark.parametrize('method,url,target,message', ADMIN_FAILURES)
def test_admin_json_failures(admin_client, caplog, method, url, target, message):
    with patch(target, database_down):
        response = getattr(admin_client, method)(url)

    assert response.status_code == 500 and response.json == {'success': False, 'message': message}


def test_every_cache_action_failure(app, admin_client):
    rules = [rule for rule in app.url_map.iter_rules() if rule.endpoint.startswith('admin.') and 'cache' in rule.rule]
    # Exactly these: the unused legacy clear routes were removed, so a new cache route must be added here on purpose.
    assert {rule.rule for rule in rules} == {
        '/admin/cache/stats', '/admin/cache/clear/all', '/admin/cache/clear/url/<path:url_path>',
        '/admin/cache/clear/component/<component>', '/admin/cache/warm', '/admin/cache-manager'}
    with patch.multiple('app.services.cache_management_service.CacheManagementService', get_cache_stats=database_down,
                        clear_all_caches=database_down, clear_url_caches=database_down,
                        clear_component_caches=database_down):
        for rule in rules:
            with app.test_request_context():
                url = url_for(rule.endpoint, **{name: '1' for name in rule.arguments})
            method = 'post' if 'POST' in rule.methods else 'get'
            response = getattr(admin_client, method)(url, json={'url_path': '/x', 'component': 'members'})
            body = response.get_data(as_text=True)
            assert SECRET not in body and 'Lost connection' not in body, rule.rule
            if response.status_code == 500:
                assert response.json['message'].startswith('Não foi possível'), rule.rule


@pytest.mark.parametrize('call', [
    lambda service, user: service.resend_cancelled_forms([1], user),
    lambda service, user: service.cancel_forms([1], user),
    lambda service, user: service.delete_forms([1], user),
])
def test_form_actions_mark_unexpected_failures(app_context, call):
    with patch.object(db.session, 'get', database_down):
        result = call(FormStatusService(), 1)

    assert result == (False, {}, UNEXPECTED_ERROR)


def test_deleting_a_result_that_fails_unexpectedly(authenticated_client, caplog):
    with patch('app.blueprints.results.routes.delete_form_result_by_short_id',
               return_value=(False, None, UNEXPECTED_ERROR)):
        response = authenticated_client.post('/resultados/abc12345/excluir')

    assert response.status_code == 302
    with authenticated_client.session_transaction() as session:
        assert [tuple(item) for item in session['_flashes']] == [
            ('error', 'Não foi possível excluir o resultado. Tente novamente.')]


def test_the_error_description_never_carries_the_message():
    try:
        database_down()
    except OperationalError as error:
        described = describe_error(error)
    assert 'OperationalError (database error 2013)' in described and 'database_down' in described
    assert SECRET not in described


def test_scheduler_records_show_no_exception_text(app_context, caplog):
    from app.services import scheduler_service

    try:
        database_down()
    except OperationalError as error:
        scheduler_service.record_scheduler_job_failure('cleanup_tokens', exception=error)
    scheduler_service.record_scheduler_job_missed('expire_forms')

    shown = str(scheduler_service.get_recent_failures()) + str(scheduler_service.get_recent_job_events())
    assert 'OperationalError (database error 2013)' in shown and 'Execução perdida' in shown
    assert SECRET not in shown and SECRET not in caplog.text


def test_cache_statistics_failure(app_context, caplog):
    from app.services.cache_management_service import CacheManagementService

    with patch('app.services.cache_management_service.cache') as cache:
        type(cache).cache = property(lambda self: database_down())
        stats = CacheManagementService().get_cache_stats()

    assert stats == {'error': 'Não foi possível obter as estatísticas do cache.'}


def test_success_message_shows_an_apostrophe_once(authenticated_client, confirmed_user):
    patient = Patient(name="Joana D'Ávila", email='joana@example.test', professional_id=confirmed_user.id)
    db.session.add(patient)
    db.session.commit()
    with patch('app.blueprints.forms_management.routes.send_forms_email', return_value=True), \
            patch('app.blueprints.forms_management.routes.is_email_configured', return_value=True):
        page = authenticated_client.post('/avaliacoes/', follow_redirects=True, data={
            'form_type': 'existing_patient', 'recipient_email': patient.email, 'forms': ['form1']}).get_data(as_text=True)

    assert 'com sucesso para Joana D&#39;Ávila!' in page


@pytest.mark.parametrize('reason,shown', DISPLAY_MESSAGES.items())
def test_form_validation_reasons_are_shown_in_portuguese_and_logged_as_before(app, caplog, reason, shown):
    with app.test_request_context(method='POST', json={}):
        response, status = ResponseHelper.validation_error(reason)

    assert status == 400
    assert response.get_json() == {'success': False, 'flash_message': shown, 'flash_category': 'error'}
    assert reason in caplog.text and shown not in caplog.text
