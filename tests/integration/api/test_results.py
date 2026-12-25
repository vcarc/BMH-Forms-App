"""Result route contracts with real persistence and mocked PDF/SMTP boundaries."""
import importlib
import json
from uuid import uuid4
from unittest.mock import patch

from cachelib import SimpleCache
from flask import Response
import pytest

from app.extensions import db
from app.blueprints.results.pdf_utils import generate_pdf_response_from_url
from app.models import FormResult, ResultEmailLog, UserResponse


@pytest.fixture
def completed_result(sample_patient, confirmed_user):
    questions = importlib.import_module('app.blueprints.forms.form1.questions').QUESTIONS
    answers = {str(number): 3 for number in range(1, len(questions) + 1)}
    scorer = importlib.import_module('app.blueprints.forms.form1.scoring')
    result = FormResult(user_identifier=sample_patient.email, patient_id=sample_patient.id,
                        form_name='form1', professional_id=str(confirmed_user.id),
                        form_token=uuid4().hex, submission_status='completed',
                        result_data=json.dumps(scorer.process_responses(answers)))
    db.session.add(result)
    for question, answer in answers.items():
        db.session.add(UserResponse(user_identifier=sample_patient.email,
                                    professional_id=str(confirmed_user.id), form_name='form1',
                                    form_token=result.form_token, question_id=int(question), answer=str(answer)))
    db.session.commit()
    return result


def test_result_owner_can_view_patient_result(authenticated_client, completed_result, sample_patient):
    response = authenticated_client.get(f'/resultados/{completed_result.short_id}')
    assert response.status_code == 200
    assert sample_patient.name in response.get_data(as_text=True)


@pytest.mark.parametrize('logged_in', [False, True], ids=['anonymous', 'other-professional'])
def test_private_result_actions_require_authorization(client, completed_result, sample_user, logged_in):
    if logged_in:
        with client.session_transaction() as session:
            session.update(user_id=sample_user.id, user_email=sample_user.email, is_admin=False)
    original = (completed_result.share_id, completed_result.recipient_email, completed_result.form_token)
    short_id = completed_result.short_id
    with patch('app.blueprints.results.pdf_utils.generate_pdf_response_from_url') as generate, \
            patch('app.blueprints.results.utils.send_result_email_with_pdf') as send:
        for suffix in ('', '/pdf'):
            response = client.get(f'/resultados/{short_id}{suffix}')
            assert response.status_code == 302
            assert response.location == '/login'
        for method in ('GET', 'POST'):
            response = client.open(f'/resultados/{short_id}/enviar', method=method)
            assert response.status_code == 302
            assert response.location == ('/dashboard/' if logged_in else '/login')
            assert completed_result.user_identifier not in response.get_data(as_text=True)
        response = client.post(f'/resultados/{short_id}/enviar-email',
                               json={'email': 'recipient@example.test'})
        assert response.status_code == (403 if logged_in else 401)
        assert response.json['success'] is False
        for payload in ({}, {'formIds': str(completed_result.id)}):
            response = client.post(f'/resultados/{short_id}/excluir', data=payload)
            assert response.status_code == 302
            assert response.location == '/dashboard/'
            db.session.expire_all()
            assert db.session.get(FormResult, completed_result.id) is not None
        generate.assert_not_called()
        send.assert_not_called()
    db.session.refresh(completed_result)
    assert (completed_result.share_id, completed_result.recipient_email, completed_result.form_token) == original
    assert ResultEmailLog.query.count() == 0
    assert UserResponse.query.count() == 32


def test_missing_result_redirects_to_dashboard(authenticated_client):
    response = authenticated_client.get('/resultados/nonexistent')
    assert response.status_code == 302
    assert response.location == '/dashboard/'


def test_pdf_response_uses_pdf_generator(authenticated_client, completed_result):
    pdf = Response(b'%PDF-synthetic', mimetype='application/pdf')
    with patch('app.blueprints.results.pdf_utils.generate_pdf_response_from_url', return_value=pdf) as generate:
        response = authenticated_client.get(f'/resultados/{completed_result.short_id}/pdf')
    assert response.status_code == 200
    assert response.mimetype == 'application/pdf'
    assert response.data == b'%PDF-synthetic'
    generate.assert_called_once()
    assert generate.call_args.args[0] == completed_result.short_id




@pytest.mark.parametrize('name, sent', [
    ('Maria', 'filename=BMH_Form_Maria_abc.pdf'),
    ('João', "filename*=UTF-8''BMH_Form_Jo%C3%A3o_abc.pdf"),
    ('Łukasz Ana', "filename*=UTF-8''BMH_Form_%C5%81ukasz%20Ana_abc.pdf"),
])
def test_pdf_download_names_the_patient_in_a_header_the_server_can_send(app, name, sent):
    with patch('app.blueprints.results.pdf_utils.run_playwright_in_process', return_value=b'%PDF-synthetic'), app.test_request_context():
        response = generate_pdf_response_from_url('abc', name, 'Form')
    header = response.headers['Content-Disposition']
    assert header.startswith('attachment;') and sent in header
    header.encode('latin-1')  # what the server does with every header
    assert response.get_data() == b'%PDF-synthetic'


def test_email_success_persists_log_and_prevents_accidental_duplicate(authenticated_client, completed_result):
    url = f'/resultados/{completed_result.short_id}/enviar-email'
    payload = {'email': 'recipient@example.test', 'attach_pdf': False}
    with patch('app.blueprints.results.utils.send_result_email_with_pdf', return_value=True) as send:
        response = authenticated_client.post(url, json=payload)
        assert response.status_code == 200
        assert response.json['success'] is True
        duplicate = authenticated_client.post(url, json=payload)
        assert duplicate.status_code == 200
        assert duplicate.json['confirm_resend'] is True
        send.assert_called_once()
        arguments = send.call_args.kwargs
        assert arguments['recipient_email'] == payload['email']
        assert arguments['attach_pdf'] is False
        assert arguments['result']['id'] == completed_result.id
        assert arguments['form_result_obj'] is completed_result
        assert completed_result.share_id in arguments['share_url']
        assert duplicate.json['confirm_url'] == f'/resultados/{completed_result.short_id}/enviar'
        confirm_page = authenticated_client.get(duplicate.json['confirm_url'])
        assert confirm_page.status_code == 200
        assert completed_result.user_identifier in confirm_page.get_data(as_text=True)
        resent = authenticated_client.post(url, json={**payload, 'force_resend': True, 'attach_pdf': True})
        assert resent.status_code == 200
        assert resent.json['success'] is True
        assert send.call_count == 2
        assert send.call_args.kwargs['attach_pdf'] is True
    logs = ResultEmailLog.query.filter_by(result_id=completed_result.id, email=payload['email']).all()
    assert len(logs) == 2
    assert all(log.professional_id == completed_result.professional_id for log in logs)


def test_email_failure_does_not_create_success_log(authenticated_client, completed_result):
    with patch('app.blueprints.results.utils.send_result_email_with_pdf', return_value=False):
        response = authenticated_client.post(f'/resultados/{completed_result.short_id}/enviar-email',
                                              json={'email': 'recipient@example.test'})
    assert response.status_code == 500
    assert response.json['success'] is False
    assert ResultEmailLog.query.filter_by(result_id=completed_result.id).count() == 0


def test_deleting_result_removes_only_its_submission_and_email_logs(authenticated_client, completed_result):
    result_id, short_id, token = completed_result.id, completed_result.short_id, completed_result.form_token
    other_token = uuid4().hex
    other = FormResult(user_identifier=completed_result.user_identifier, patient_id=completed_result.patient_id,
                       form_name=completed_result.form_name, professional_id=completed_result.professional_id,
                       form_token=other_token, submission_status='completed')
    answer = UserResponse(user_identifier=other.user_identifier, professional_id=other.professional_id,
                          form_name=other.form_name, form_token=other_token, question_id=1, answer='4')
    db.session.add_all([other, answer])
    db.session.flush()
    logs = [ResultEmailLog(result_id=record.id, email='recipient@example.test',
                           professional_id=record.professional_id) for record in (completed_result, other)]
    db.session.add_all(logs)
    db.session.commit()
    other_id, answer_id, log_id = other.id, answer.id, logs[1].id

    response = authenticated_client.post(f'/resultados/{short_id}/excluir')

    assert response.status_code == 302
    assert response.location == '/dashboard/'
    db.session.expire_all()
    assert db.session.get(FormResult, result_id) is None
    assert UserResponse.query.filter_by(form_token=token).count() == 0
    assert ResultEmailLog.query.filter_by(result_id=result_id).count() == 0
    assert db.session.get(FormResult, other_id).form_token == other_token
    assert db.session.get(UserResponse, answer_id).answer == '4'
    assert db.session.get(ResultEmailLog, log_id).result_id == other_id



def test_missing_email_is_rejected_without_sending_or_writing(authenticated_client, completed_result):
    with patch('app.blueprints.results.utils.send_result_email_with_pdf') as send:
        response = authenticated_client.post(f'/resultados/{completed_result.short_id}/enviar-email', json={})
    assert response.status_code == 400
    assert response.json['success'] is False
    send.assert_not_called()
    assert ResultEmailLog.query.count() == 0
    db.session.refresh(completed_result)
    assert completed_result.recipient_email is None


def test_pdf_failure_returns_to_result_without_caching_failure(authenticated_client, completed_result):
    with patch('app.blueprints.results.pdf_utils.generate_pdf_response_from_url',
               side_effect=RuntimeError('Synthetic PDF failure')) as generate, \
            patch('app.services.cache_management_service.CacheManagementService.cache_pdf') as cache_pdf:
        response = authenticated_client.get(f'/resultados/{completed_result.short_id}/pdf')
    assert response.status_code == 302
    assert response.location == f'/resultados/{completed_result.short_id}'
    generate.assert_called_once()
    cache_pdf.assert_not_called()
    with authenticated_client.session_transaction() as session:
        assert session['_flashes'][-1][0] == 'error'


def test_fresh_and_cached_pdf_downloads_are_the_same_private_file(authenticated_client, completed_result, sample_patient, sample_user):
    sample_patient.name = 'João Łukasz'
    completed_result.generate_share_id()
    db.session.commit()
    url = f'/resultados/{completed_result.short_id}/pdf'
    shared = f'{url}?share_id={completed_result.share_id}'
    with patch('app.services.cache_management_service.cache', SimpleCache()), \
            patch('app.blueprints.results.pdf_utils.run_playwright_in_process', return_value=b'%PDF-synthetic') as generate:
        fresh, cached = authenticated_client.get(url), authenticated_client.get(url)
        with authenticated_client.session_transaction() as session:
            session.clear()
        logged_out = authenticated_client.get(url)
        unverified_link = authenticated_client.get(shared)
        with authenticated_client.session_transaction() as session:
            session['verified_shares'] = {completed_result.share_id: '2999-01-01T00:00:00'}
        by_link = authenticated_client.get(shared)
        with authenticated_client.session_transaction() as session:
            session.update(user_id=sample_user.id, user_email=sample_user.email)
        another_professional = authenticated_client.get(url)

    generate.assert_called_once()  # everything after the first download came from the server's cache
    for response in (fresh, cached, by_link):
        assert response.status_code == 200
        assert response.data == b'%PDF-synthetic'
        assert response.headers['Content-Type'] == 'application/pdf'
        assert response.headers['Cache-Control'] == 'private, no-store'
        assert response.headers['Content-Disposition'] == fresh.headers['Content-Disposition']
    disposition = fresh.headers['Content-Disposition']
    assert disposition.startswith('attachment;') and "filename*=UTF-8''BMH_" in disposition and 'Jo%C3%A3o%20%C5%81ukasz' in disposition
    for response in (logged_out, unverified_link, another_professional):
        assert response.status_code == 302 and response.location == '/login'
        assert b'%PDF' not in response.data


# --- Nothing opens a result without the verified email code ---------------------------------------------------

@pytest.mark.parametrize('address', ['/shared-result/{token}', '/shared-result/{token}?print_mode=1', '/resultados/{short}?token={token}',
                                     '/resultados/{short}/pdf?token={token}', '/resultados/{short}?token={token}&print_mode=1',
                                     '/resultados/{short}?share_id={share}', '/resultados/{short}/pdf?share_id={share}'])
def test_no_link_opens_a_result_or_its_pdf_without_the_code(client, completed_result, sample_patient, address):
    completed_result.share_token = uuid4().hex  # rows from before the email code still have one
    completed_result.recipient_email = sample_patient.email
    completed_result.generate_share_id()
    db.session.commit()
    address = address.format(token=completed_result.share_token, short=completed_result.short_id, share=completed_result.share_id)
    with patch('app.blueprints.results.pdf_utils.run_playwright_in_process') as generate:
        response = client.get(address, environ_base={'REMOTE_ADDR': '203.0.113.9'})
    assert response.status_code == 404 if address.startswith('/shared-result') else response.location == '/login'
    assert sample_patient.name not in response.get_data(as_text=True)
    generate.assert_not_called()


def test_a_failed_pdf_brings_the_patient_back_to_the_shared_result(client, completed_result, sample_patient):
    share = completed_result.generate_share_id()
    completed_result.recipient_email = sample_patient.email
    db.session.commit()
    with client.session_transaction() as session:
        session['verified_shares'] = {share: '2999-01-01T00:00:00'}
    with patch('app.blueprints.results.pdf_utils.run_playwright_in_process', side_effect=RuntimeError('Synthetic PDF failure')):
        response = client.get(f'/resultados/{completed_result.short_id}/pdf?share_id={share}', follow_redirects=True)
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert sample_patient.name in page and 'Erro ao gerar PDF' in page
