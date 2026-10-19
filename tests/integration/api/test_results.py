"""Result route contracts with real persistence and mocked PDF/SMTP boundaries."""
import importlib
import json
from unittest.mock import patch

from flask import Response
import pytest

from app.extensions import db
from app.models import FormResult, ResultEmailLog, UserResponse


@pytest.fixture
def completed_result(sample_patient, confirmed_user):
    questions = importlib.import_module('app.blueprints.forms.form1.questions').QUESTIONS
    answers = {str(number): 3 for number in range(1, len(questions) + 1)}
    scorer = importlib.import_module('app.blueprints.forms.form1.scoring')
    result = FormResult(user_identifier=sample_patient.email, patient_id=sample_patient.id,
                        form_name='form1', professional_id=str(confirmed_user.id),
                        form_token='synthetic-result-token', submission_status='completed',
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


def test_anonymous_user_cannot_view_private_result(client, completed_result):
    response = client.get(f'/resultados/{completed_result.short_id}')
    assert response.status_code == 302
    assert response.location == '/login'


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


def test_other_professional_cannot_download_pdf(client, completed_result, sample_user):
    with client.session_transaction() as session:
        session.update(user_id=sample_user.id, user_email=sample_user.email, is_admin=False)
    with patch('app.blueprints.results.pdf_utils.generate_pdf_response_from_url') as generate:
        response = client.get(f'/resultados/{completed_result.short_id}/pdf')
    assert response.status_code == 302
    assert response.location == '/login'
    generate.assert_not_called()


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
    assert ResultEmailLog.query.filter_by(result_id=completed_result.id, email=payload['email']).count() == 1


def test_email_failure_does_not_create_success_log(authenticated_client, completed_result):
    with patch('app.blueprints.results.utils.send_result_email_with_pdf', return_value=False):
        response = authenticated_client.post(f'/resultados/{completed_result.short_id}/enviar-email',
                                              json={'email': 'recipient@example.test'})
    assert response.status_code == 500
    assert response.json['success'] is False
    assert ResultEmailLog.query.filter_by(result_id=completed_result.id).count() == 0


def test_share_token_regeneration_updates_persisted_token(authenticated_client, completed_result):
    old = completed_result.share_id
    response = authenticated_client.post(f'/resultados/regenerate-share-token/{completed_result.short_id}')
    assert response.status_code == 200
    assert response.json['success'] is True
    db.session.refresh(completed_result)
    assert completed_result.share_id
    assert completed_result.share_id != old


def test_deleting_result_removes_persisted_record(authenticated_client, completed_result):
    result_id = completed_result.id
    response = authenticated_client.post(f'/resultados/{completed_result.short_id}/excluir')
    assert response.status_code == 302
    assert db.session.get(FormResult, result_id) is None
