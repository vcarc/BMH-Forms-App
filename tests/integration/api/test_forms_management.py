"""HTTP workflows for sending, confirming resends and cancelling patient forms."""

from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest

from app.extensions import db
from app.models import Patient, FormResult


@pytest.fixture
def mail(monkeypatch):
    send = Mock(return_value=True)
    monkeypatch.setattr('app.blueprints.forms_management.routes.send_forms_email', send)
    monkeypatch.setattr('app.blueprints.forms_management.utils.send_forms_email', send)
    return send


@pytest.fixture
def foreign_patient(admin_user):
    patient = Patient(name='Unrelated synthetic patient',
                      email=f'other-{uuid4().hex}@example.test', professional_id=admin_user.id)
    db.session.add(patient)
    db.session.commit()
    return patient


def create_form(patient, status='pending', name='form1'):
    result = FormResult(patient_id=patient.id, user_identifier=patient.email,
                        professional_id=str(patient.professional_id), form_name=name,
                        submission_status=status, form_token=uuid4().hex)
    db.session.add(result)
    db.session.commit()
    return result


def assert_mail_links(send, patient, forms):
    send.assert_called_once()
    recipient, name, selected, links, professional_name, professional_email = send.call_args.args
    assert recipient == patient.email
    assert name == patient.name
    assert set(selected) == {form.form_name for form in forms}
    expected = {(form.form_name, form.form_token) for form in forms}
    actual = set()
    for link in links:
        url = urlsplit(link)
        query = parse_qs(url.query)
        assert query['prof'] == [str(patient.professional_id)]
        actual.add((url.path.strip('/'), query['token'][0]))
    assert actual == expected
    assert len(links) == len(forms)


def test_forms_page_shows_all_types_and_only_owned_patients(authenticated_client, sample_patient, foreign_patient):
    response = authenticated_client.get('/avaliacoes/')
    assert response.status_code == 200
    content = response.get_data(as_text=True)
    for name in ('form1', 'form2', 'form3', 'form4'):
        assert f'value="{name}"' in content
    assert sample_patient.name in content
    assert foreign_patient.name not in content
    assert foreign_patient.email not in content


def test_anonymous_requests_cannot_view_send_resend_or_cancel(client, sample_patient, mail):
    form = create_form(sample_patient)
    responses = [
        client.get('/avaliacoes/'),
        client.post('/avaliacoes/', data={'form_type': 'existing_patient',
                    'recipient_email': sample_patient.email, 'forms': ['form1']}),
        client.post(f'/avaliacoes/reenviar/{form.id}', data={'force_resend': 'true'}),
        client.post(f'/avaliacoes/cancelar/{form.id}', data={'formIds': str(form.id)}),
    ]
    for response in responses:
        assert response.status_code == 302
        assert response.location == '/login'
    db.session.refresh(form)
    assert form.submission_status == 'pending'
    assert FormResult.query.count() == 1
    mail.assert_not_called()


def test_send_all_form_types_to_existing_patient(authenticated_client, sample_patient, mail):
    response = authenticated_client.post('/avaliacoes/', data={
        'form_type': 'existing_patient', 'recipient_email': sample_patient.email,
        'forms': ['form1', 'form2', 'form3', 'form4'],
    })
    assert response.status_code == 302
    assert response.location == '/dashboard/'
    forms = FormResult.query.all()
    assert len(forms) == 4
    assert {form.form_name for form in forms} == {'form1', 'form2', 'form3', 'form4'}
    assert all(form.patient_id == sample_patient.id and form.submission_status == 'pending' for form in forms)
    assert len({form.form_token for form in forms}) == 4
    assert_mail_links(mail, sample_patient, forms)


def test_send_to_new_patient_creates_owned_patient_and_link(authenticated_client, confirmed_user, mail):
    email = f'new-{uuid4().hex}@example.test'
    response = authenticated_client.post('/avaliacoes/', data={
        'form_type': 'new_patient', 'patient_email': email,
        'patient_name': 'Synthetic Patient', 'forms': ['form1'],
    })
    assert response.status_code == 302
    assert response.location == '/dashboard/'
    patient = Patient.query.one()
    assert patient.email == email
    assert patient.name == 'Synthetic Patient'
    assert patient.professional_id == confirmed_user.id
    form = FormResult.query.one()
    assert form.patient_id == patient.id
    assert form.submission_status == 'pending'
    assert_mail_links(mail, patient, [form])


@pytest.mark.parametrize('invalid', ['no-forms', 'invalid-email', 'unknown-patient', 'invalid-form'])
def test_invalid_send_has_no_form_or_patient_side_effects(authenticated_client, sample_patient, mail, invalid):
    data = {'form_type': 'existing_patient', 'recipient_email': sample_patient.email, 'forms': ['form1']}
    if invalid == 'no-forms':
        data['forms'] = []
    elif invalid == 'invalid-email':
        data = {'form_type': 'new_patient', 'patient_email': 'invalid-email',
                'patient_name': 'Synthetic Patient', 'forms': ['form1']}
    elif invalid == 'unknown-patient':
        data['recipient_email'] = 'missing@example.test'
    else:
        data['forms'] = ['not-a-form']
    response = authenticated_client.post('/avaliacoes/', data=data)
    assert response.status_code == 302
    assert response.location == '/avaliacoes/'
    assert Patient.query.one().id == sample_patient.id
    assert FormResult.query.count() == 0
    mail.assert_not_called()
    with authenticated_client.session_transaction() as session:
        assert session['_flashes'][-1][0] == 'error'


def test_resend_existing_form_requires_confirmation_then_replaces_link(authenticated_client, sample_patient, mail):
    old = create_form(sample_patient)
    old_token = old.form_token
    data = {'form_type': 'existing_patient', 'recipient_email': sample_patient.email, 'forms': ['form1']}
    response = authenticated_client.post('/avaliacoes/', data=data)
    assert response.status_code == 200
    assert FormResult.query.one().form_token == old_token
    mail.assert_not_called()
    with authenticated_client.session_transaction() as session:
        assert session['pending_forms']['recipient_email'] == sample_patient.email
        assert session['submission_token']
    response = authenticated_client.post('/avaliacoes/', data={**data, 'force_resend': 'true'})
    assert response.status_code == 302
    assert response.location == '/dashboard/'
    new = FormResult.query.one()
    assert new.form_token != old_token
    assert new.submission_status == 'pending'
    assert_mail_links(mail, sample_patient, [new])


def test_cancelled_form_resend_uses_confirmation_and_new_token(authenticated_client, sample_patient, mail):
    old = create_form(sample_patient, status='cancelled')
    old_id, old_token = old.id, old.form_token
    response = authenticated_client.post(f'/avaliacoes/reenviar/{old_id}')
    assert response.status_code == 200
    assert FormResult.query.one().form_token == old_token
    mail.assert_not_called()
    with authenticated_client.session_transaction() as session:
        token = session['submission_token']
    response = authenticated_client.post(f'/avaliacoes/reenviar/{old_id}', data={
        'force_resend': 'true', 'submission_token': token,
    })
    assert response.status_code == 302
    assert response.location == '/dashboard/'
    new = FormResult.query.one()
    assert new.form_token != old_token
    assert new.submission_status == 'pending'
    assert_mail_links(mail, sample_patient, [new])
    with authenticated_client.session_transaction() as session:
        assert 'submission_token' not in session


def test_cancel_only_changes_owned_pending_forms(authenticated_client, sample_patient, foreign_patient):
    pending = create_form(sample_patient)
    completed = create_form(sample_patient, 'completed', 'form2')
    foreign = create_form(foreign_patient)
    response = authenticated_client.post(f'/avaliacoes/cancelar/{pending.id}', data={
        'formIds': f'{pending.id},{completed.id},{foreign.id}',
    })
    assert response.status_code == 302
    assert response.location == '/dashboard/'
    db.session.expire_all()
    assert db.session.get(FormResult, pending.id).submission_status == 'cancelled'
    assert db.session.get(FormResult, completed.id).submission_status == 'completed'
    assert db.session.get(FormResult, foreign.id).submission_status == 'pending'
    assert FormResult.query.count() == 3


def test_cannot_send_or_resend_another_professionals_patient(authenticated_client, foreign_patient, mail):
    foreign = create_form(foreign_patient, 'cancelled')
    original_token = foreign.form_token
    for path, data in [
        ('/avaliacoes/', {'form_type': 'existing_patient',
                         'recipient_email': foreign_patient.email, 'forms': ['form1']}),
        (f'/avaliacoes/reenviar/{foreign.id}', {'force_resend': 'true'}),
    ]:
        response = authenticated_client.post(path, data=data)
        assert response.status_code == 302
        with authenticated_client.session_transaction() as session:
            assert session['_flashes'][-1][0] == 'error'
    db.session.refresh(foreign)
    assert foreign.form_token == original_token
    assert foreign.submission_status == 'cancelled'
    assert FormResult.query.count() == 1
    mail.assert_not_called()


def test_email_failure_is_reported_without_success_message(authenticated_client, sample_patient, mail):
    mail.return_value = False
    response = authenticated_client.post('/avaliacoes/', data={
        'form_type': 'existing_patient', 'recipient_email': sample_patient.email, 'forms': ['form1'],
    })
    assert response.status_code == 302
    assert response.location == '/avaliacoes/'
    mail.assert_called_once()
    assert mail.call_args.args[0] == sample_patient.email
    with authenticated_client.session_transaction() as session:
        category, message = session['_flashes'][-1]
    assert category == 'error'
    assert 'Erro ao enviar e-mail' in message


@pytest.mark.parametrize('name', ["D'Ávila", 'D’Ávila', 'João Gonçalves', 'Müller'])
def test_patient_names_with_apostrophes_and_accents_are_stored_sent_and_shown_as_text(
        authenticated_client, mail, name):
    email = f'new-{uuid4().hex}@example.test'
    response = authenticated_client.post('/avaliacoes/', data={
        'form_type': 'new_patient', 'patient_email': email, 'patient_name': name, 'forms': ['form1']},
        follow_redirects=True)
    patient = Patient.query.one()
    assert patient.name == name
    assert mail.call_args.args[1] == name
    page = response.get_data(as_text=True)
    assert 'com sucesso para ' + name.replace("'", '&#39;') in page and '&amp;#' not in page
    # Sending again to the same patient passes the stored name on unchanged
    mail.reset_mock()
    authenticated_client.post('/avaliacoes/', data={
        'form_type': 'existing_patient', 'recipient_email': email, 'forms': ['form2']})
    assert mail.call_args.args[1] == name


@pytest.mark.parametrize('name', ['João×Silva', 'Maria 2', '<b>Maria</b>', 'Maria & Silva'])
def test_invalid_patient_names_are_still_refused(authenticated_client, mail, name):
    response = authenticated_client.post('/avaliacoes/', data={
        'form_type': 'new_patient', 'patient_email': f'new-{uuid4().hex}@example.test', 'patient_name': name,
        'forms': ['form1']})
    assert response.status_code == 302
    assert Patient.query.count() == 0 and mail.call_count == 0
