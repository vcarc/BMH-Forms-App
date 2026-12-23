"""Form lifecycle regression tests through the actual session-based HTTP endpoints."""
from uuid import uuid4
from unittest.mock import patch

import pytest
from app.extensions import db
from app.models import FormResult, Patient, UserResponse
import importlib


@pytest.fixture
def pending_form(request, app_context, confirmed_user):
    form_name = getattr(request, "param", "form1")
    patient = Patient(name='Synthetic patient', email='workflow@example.test', professional_id=confirmed_user.id)
    db.session.add(patient)
    db.session.flush()
    form = FormResult(user_identifier=patient.email, patient_id=patient.id, form_name=form_name,
                      professional_id=str(confirmed_user.id), form_token=uuid4().hex,
                      submission_status='pending')
    db.session.add(form)
    db.session.commit()
    return form


def url(form, action):
    return f'/{form.form_name}/{action}?token={form.form_token}&prof={form.professional_id}'


def start(client, form):
    response = client.get(url(form, 'intro') + '&show_intro=true')
    assert response.status_code == 200




@pytest.mark.parametrize('query', ['', '?token=invalid&prof=1'])
def test_invalid_link_redirects_without_access(client, query):
    response = client.get('/form1/intro' + query)
    assert response.status_code == 302
    assert response.location == '/login'


@pytest.mark.parametrize('query', [
    '',
    '?token=abc&prof=1',
    '?a=1&a=2&name=%C3%A9+x%26y',
    '?_method=POST&endpoint=x',
    '?_external=1&_scheme=ftp&_anchor=x',
    '?next=https://example.invalid//x&x=%0d%0aSet-Cookie:%20a=b',
])
def test_form_root_redirects_to_intro_with_the_query_unchanged(client, query):
    response = client.get('/form1/' + query)
    assert response.status_code == 302
    assert response.location == '/form1/intro' + query


def test_professional_cannot_answer_patient_form(client, pending_form):
    with client.session_transaction() as session:
        session['user_id'] = int(pending_form.professional_id)
        session['user_email'] = 'confirmed@example.com'
    response = client.get(url(pending_form, 'intro'))
    assert response.status_code == 302
    assert response.location == "/login"
    assert pending_form.submission_status == 'pending'
    assert UserResponse.query.filter_by(form_token=pending_form.form_token).count() == 0




def test_missing_answer_is_rejected(client, pending_form):
    start(client, pending_form)
    response = client.post(url(pending_form, 'save-answer'), json={'question_id': 1})
    assert response.status_code == 400
    assert UserResponse.query.count() == 0
    db.session.refresh(pending_form)
    assert pending_form.submission_status == 'pending'


def test_completion_requires_all_answers(client, pending_form):
    start(client, pending_form)
    response = client.post(url(pending_form, 'complete'), json={})
    assert response.status_code == 400
    db.session.refresh(pending_form)
    assert pending_form.submission_status == 'pending'


@pytest.mark.parametrize("pending_form", ["form1", "form2", "form3", "form4"], indirect=True)
def test_complete_form_persists_answers_and_result(client, pending_form):
    start(client, pending_form)
    questions = importlib.import_module(f"app.blueprints.forms.{pending_form.form_name}.questions")
    for number in range(1, len(questions.QUESTIONS) + 1):
        response = client.post(url(pending_form, 'save-answer'), json={'question_id': number, 'answer': 3})
        assert response.status_code == 200
        assert response.json['success'] is True
        if number == 2:
            resumed = client.get(url(pending_form, 'intro'))
            assert resumed.status_code == 302
            assert '/question/2?' in resumed.location
            assert UserResponse.query.filter_by(form_token=pending_form.form_token).count() == 0
            db.session.refresh(pending_form)
            assert pending_form.submission_status == 'pending'
    response = client.post(url(pending_form, 'complete'), json={})
    assert response.status_code == 200 and response.json['success']
    assert response.json['redirect_url']
    db.session.refresh(pending_form)
    assert pending_form.submission_status == 'completed'
    assert pending_form.result_data
    answers = UserResponse.query.filter_by(form_token=pending_form.form_token).all()
    assert {row.question_id: row.answer for row in answers} == {
        number: '3' for number in range(1, len(questions.QUESTIONS) + 1)}
    assert all(row.professional_id == pending_form.professional_id for row in answers)


def test_invalid_question_does_not_create_answers(client, pending_form):
    start(client, pending_form)
    response = client.get(url(pending_form, 'question/999'))
    assert response.status_code == 302
    assert UserResponse.query.filter_by(form_token=pending_form.form_token).count() == 0


def test_answer_storage_failure_is_reported(client, pending_form):
    start(client, pending_form)
    with patch('app.blueprints.forms.session_service.FormSessionService.store_answer', return_value=False):
        response = client.post(url(pending_form, 'save-answer'), json={'question_id': 1, 'answer': 3})
    assert response.status_code == 500
    db.session.refresh(pending_form)
    assert pending_form.submission_status == 'pending'
