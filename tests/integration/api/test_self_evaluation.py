"""
Integration tests for self_evaluation (Paciente Zero) routes: /paciente-zero/*.
"""

import json
from uuid import uuid4
from urllib.parse import urlsplit, parse_qs

import pytest
from app.extensions import db
from app.models import FormResult, UserResponse


@pytest.mark.integration
class TestSelfEvaluationAccess:
    """Test access to Paciente Zero routes."""

    def test_paciente_zero_index_requires_login(self, client):
        response = client.get("/paciente-zero/")
        assert response.status_code == 302
        assert response.location == "/login"

    def test_paciente_zero_index_with_login(self, authenticated_client):
        response = authenticated_client.get("/paciente-zero/")
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        assert 'action="/paciente-zero/start"' in content
        for value, label in [('form1', 'Escala de Estágios de Mudança'),
                             ('form2', 'Roda da Saúde'),
                             ('form3', 'Rastreamento Metabólico'), ('form4', 'DASS-21')]:
            assert f'<option value="{value}">{label}</option>' in content

    def test_start_rejects_empty_or_invalid_selection_without_creating_records(self, authenticated_client):
        for data, message in [({}, 'selecione pelo menos um formulário'),
                              ({'forms': ['invalid_form']}, 'Formulários selecionados são inválidos')]:
            response = authenticated_client.post('/paciente-zero/start', data=data)
            assert response.status_code == 302
            assert response.location == '/paciente-zero/'
            assert FormResult.query.count() == 0
            with authenticated_client.session_transaction() as session:
                category, text = session['_flashes'][-1]
                assert category == 'error'
                assert message in text
                assert 'self_eval_pending_forms' not in session


@pytest.fixture
def self_form(app_context, confirmed_user):
    def create(status='pending', owner=None, patient=None):
        owner = owner or confirmed_user
        record = FormResult(form_name='form4', user_identifier=owner.email,
                            professional_id=str(owner.id), patient_id=patient.id if patient else None,
                            form_token=uuid4().hex, submission_status=status,
                            form_data=json.dumps({'1': 3}), result_data=json.dumps({'score': 3}))
        db.session.add(record)
        db.session.commit()
        return record
    return create


def test_new_self_evaluation_creates_all_selected_forms_and_starts_first(authenticated_client, confirmed_user):
    selected = ['form4', 'form2', 'form1', 'form3']
    response = authenticated_client.post('/paciente-zero/start', data={'forms': selected})
    assert response.status_code == 302
    records = FormResult.query.all()
    assert len(records) == 4
    assert {row.form_name for row in records} == set(selected)
    assert all(row.patient_id is None and row.professional_id == str(confirmed_user.id) for row in records)
    assert all(row.user_identifier == confirmed_user.email and row.submission_status == 'pending' for row in records)
    assert len({row.form_token for row in records}) == 4
    url = urlsplit(response.location)
    assert url.path == '/form4/intro'
    first = next(row for row in records if row.form_name == selected[0])
    assert parse_qs(url.query) == {'token': [first.form_token], 'prof': [str(confirmed_user.id)]}


def test_existing_pending_evaluation_is_continued_without_replacement(authenticated_client, self_form):
    record = self_form()
    token, original_data = record.form_token, record.form_data
    response = authenticated_client.post('/paciente-zero/start', data={'forms': 'form4'})
    assert response.status_code == 302 and response.location == '/dashboard/'
    db.session.expire_all()
    assert FormResult.query.count() == 1
    assert db.session.get(FormResult, record.id).form_token == token
    assert db.session.get(FormResult, record.id).form_data == original_data


def test_completed_evaluation_requires_confirmation_and_confirmation_cannot_replay(authenticated_client, self_form):
    original = self_form('completed')
    original_id, original_token = original.id, original.form_token
    response = authenticated_client.post('/paciente-zero/start', data={'forms': 'form4'})
    assert response.status_code == 200
    assert 'action="/paciente-zero/confirm"' in response.get_data(as_text=True)
    assert FormResult.query.count() == 1
    with authenticated_client.session_transaction() as session:
        assert session['self_eval_pending_forms']['selected_forms'] == ['form4']
    confirmed = authenticated_client.post('/paciente-zero/confirm')
    assert confirmed.status_code == 302 and '/form4/' in confirmed.location
    records = FormResult.query.order_by(FormResult.id).all()
    assert len(records) == 2
    assert records[0].id == original_id and records[0].form_token == original_token
    assert records[0].submission_status == 'completed'
    assert records[1].submission_status == 'pending' and records[1].form_token != original_token
    assert records[1].form_token in confirmed.location
    replay = authenticated_client.post('/paciente-zero/confirm')
    assert replay.status_code == 302 and replay.location == '/paciente-zero/'
    assert FormResult.query.count() == 2
    with authenticated_client.session_transaction() as session:
        assert 'self_eval_pending_forms' not in session and 'self_eval_submission_token' not in session


def test_cancel_self_evaluation_persists_and_prevents_resumption(authenticated_client, self_form):
    record = self_form()
    response = authenticated_client.post('/paciente-zero/cancel', data={'formIds': record.id})
    assert response.status_code == 302 and response.location == '/dashboard/'
    db.session.refresh(record)
    assert record.submission_status == 'cancelled'
    denied = authenticated_client.get(f'/form4/?token={record.form_token}&prof={record.professional_id}')
    assert denied.status_code == 302
    assert record.submission_status == 'cancelled'


@pytest.mark.parametrize('field', ['short_id', 'formIds'])
def test_delete_self_evaluation_removes_only_its_token_scoped_answers(authenticated_client, self_form, field):
    target, sibling = self_form('completed'), self_form('completed')
    target_id, sibling_id = target.id, sibling.id
    tokens = [target.form_token, sibling.form_token]
    for record in (target, sibling):
        db.session.add(UserResponse(user_identifier=record.user_identifier, form_name=record.form_name,
                                   professional_id=record.professional_id, form_token=record.form_token,
                                   question_id=1, answer='3'))
    db.session.commit()
    response = authenticated_client.post('/paciente-zero/delete', data={field: target.short_id if field == 'short_id' else str(target.id)})
    assert response.status_code == 302 and response.location == '/dashboard/'
    db.session.expire_all()
    assert db.session.get(FormResult, target_id) is None
    assert db.session.get(FormResult, sibling_id) is not None
    assert UserResponse.query.filter_by(form_token=tokens[0]).count() == 0
    assert UserResponse.query.filter_by(form_token=tokens[1]).count() == 1


@pytest.mark.parametrize('action', ['cancel', 'delete'])
def test_other_professional_cannot_mutate_self_evaluation(authenticated_client, self_form, sample_user, action):
    record = self_form(owner=sample_user)
    original_token = record.form_token
    response = authenticated_client.post(f'/paciente-zero/{action}', data={'formIds': record.id})
    assert response.status_code == 302
    assert response.location == '/dashboard/'
    with authenticated_client.session_transaction() as session:
        assert session['_flashes'][-1][0] == 'error'
    db.session.expire_all()
    assert db.session.get(FormResult, record.id).submission_status == 'pending'
    assert db.session.get(FormResult, record.id).form_token == original_token


@pytest.mark.parametrize('field', ['formIds', 'short_id'])
def test_self_delete_rejects_patient_results(authenticated_client, self_form, sample_patient, field):
    record = self_form('completed', patient=sample_patient)
    owned = self_form('completed')
    original_ids = {record.id, owned.id}
    response = authenticated_client.post('/paciente-zero/delete', data={field: f'{owned.id},{record.id}' if field == 'formIds' else record.short_id})
    assert response.status_code == 302
    db.session.expire_all()
    assert {row.id for row in FormResult.query.all()} == original_ids


@pytest.mark.parametrize('action', ['cancel', 'delete'])
def test_malformed_batch_ids_are_rejected_without_partial_changes(authenticated_client, self_form, action):
    record = self_form()
    response = authenticated_client.post(f'/paciente-zero/{action}', data={'formIds': f'{record.id},invalid'})
    assert response.status_code == 302 and response.location == '/dashboard/'
    db.session.expire_all()
    assert db.session.get(FormResult, record.id).submission_status == 'pending'


def test_self_evaluation_mutations_require_login(client, self_form):
    record = self_form()
    original_token = record.form_token
    for action in ('start', 'confirm', 'cancel', 'delete'):
        response = client.post(f'/paciente-zero/{action}', data={
            'forms': 'form4', 'formIds': record.id,
        })
        assert response.status_code == 302
        assert response.location == '/login'
        db.session.expire_all()
        assert FormResult.query.count() == 1
        persisted = db.session.get(FormResult, record.id)
        assert persisted.submission_status == 'pending'
        assert persisted.form_token == original_token
