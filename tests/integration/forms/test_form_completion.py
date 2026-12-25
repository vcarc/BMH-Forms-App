"""Completion HTTP boundaries not covered by successful form journeys."""
from uuid import uuid4

import pytest

from app.extensions import db
from app.models import FormResult, UserResponse


@pytest.fixture
def pending_result(sample_patient):
    result = FormResult(form_name='form1', user_identifier=sample_patient.email,
                        professional_id=str(sample_patient.professional_id), patient_id=sample_patient.id,
                        form_token=uuid4().hex, submission_status='pending')
    db.session.add(result)
    db.session.commit()
    return result


def complete_url(result):
    return f'/form1/complete?token={result.form_token}&prof={result.professional_id}'


def assert_unchanged(result):
    db.session.refresh(result)
    assert result.submission_status == 'pending'
    assert UserResponse.query.filter_by(form_token=result.form_token).count() == 0


@pytest.mark.parametrize('invalid', ['missing-token', 'missing-professional', 'unknown-token'])
def test_invalid_completion_link_cannot_write_answers(client, pending_result, invalid):
    query = {'token': pending_result.form_token, 'prof': pending_result.professional_id}
    if invalid == 'missing-token':
        query.pop('token')
    elif invalid == 'missing-professional':
        query.pop('prof')
    else:
        query['token'] = uuid4().hex
    response = client.post('/form1/complete', query_string=query, json={})
    assert response.status_code == 400
    assert response.json['success'] is False
    assert 'Link expirado ou inválido' in response.json['flash_message']
    assert_unchanged(pending_result)


@pytest.mark.parametrize('mismatched', [False, True], ids=['missing-session', 'wrong-session-token'])
def test_completion_requires_matching_browser_session(client, pending_result, mismatched):
    if mismatched:
        response = client.get(f'/form1/intro?token={pending_result.form_token}&prof={pending_result.professional_id}&show_intro=true')
        assert response.status_code == 200
        with client.session_transaction() as session:
            draft = session['form_sessions']['form1']
            assert draft['token'] == pending_result.form_token
            draft['token'] = uuid4().hex
            session.modified = True
    response = client.post(complete_url(pending_result), json={})
    assert response.status_code == (400 if mismatched else 500)
    assert response.json['success'] is False
    expected = 'Sessão expirada' if mismatched else 'Sessão não encontrada'
    assert expected in response.json['flash_message']
    if mismatched:
        with client.session_transaction() as session:
            assert 'form1' not in session.get('form_sessions', {})
    assert_unchanged(pending_result)


def test_professional_cannot_complete_patient_questionnaire(client, pending_result):
    with client.session_transaction() as session:
        session['user_id'] = int(pending_result.professional_id)
    response = client.post(complete_url(pending_result), json={})
    assert response.status_code == 403
    assert response.json['success'] is False
    assert_unchanged(pending_result)


def test_repeated_completion_preserves_saved_result(client, pending_result):
    pending_result.submission_status = 'completed'
    pending_result.result_data = '{"total":9}'
    db.session.add(UserResponse(user_identifier=pending_result.user_identifier,
        professional_id=pending_result.professional_id, form_name='form1',
        form_token=pending_result.form_token, question_id=1, answer='3'))
    db.session.commit()
    response = client.post(complete_url(pending_result), json={})
    assert response.status_code == 200
    assert response.json['success'] is True
    assert response.json['redirect_url']
    db.session.refresh(pending_result)
    assert pending_result.submission_status == 'completed'
    assert pending_result.result_data == '{"total":9}'
    assert UserResponse.query.filter_by(form_token=pending_result.form_token).one().answer == '3'


@pytest.mark.parametrize('form_name', ['form1', 'form2', 'form3', 'form4'])
def test_only_the_questions_of_the_form_can_be_answered(app, form_name):
    from importlib import import_module
    from app.blueprints.forms.session_service import FormSessionService
    questions = import_module(f'app.blueprints.forms.{form_name}.questions')
    last, answer = len(questions.QUESTIONS), questions.MAX_ANSWER
    with app.test_request_context('/'):
        FormSessionService.create_session('token', 1, form_name, 1, 'patient@example.test')
        assert FormSessionService.store_answer(form_name, 1, answer)
        assert FormSessionService.store_answer(form_name, last, answer)
        for unknown in (-1, 0, last + 1, 999):
            assert not FormSessionService.store_answer(form_name, unknown, answer)
        assert set(FormSessionService.get_all_answers(form_name)) == {'1', str(last)}
