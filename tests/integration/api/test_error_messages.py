"""Failures reach the user as plain messages, without SQL or values, and flashed values are escaped."""

from unittest.mock import patch

import pytest
from sqlalchemy.exc import OperationalError

from app.extensions import db
from app.models import CVSMember, User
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
def test_database_failures_show_neither_sql_nor_values(app_context, caplog, call, message):
    with patch.object(db.session, 'commit', database_down):
        result = call()

    assert result == (False, message)
    assert SECRET not in caplog.text and 'database error 2013' in caplog.text


def test_form_creation_failure_returns_the_fixed_message(app_context, confirmed_user, caplog):
    with patch.object(db.session, 'commit', database_down):
        result = FormStatusService().create_forms_for_professional(confirmed_user.id, ['form1'])

    assert result == (False, [], FORMS_NOT_CREATED)
    assert SECRET not in caplog.text


def test_sql_parameters_are_hidden_from_exception_text(app_context):
    assert db.engine.hide_parameters is True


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
