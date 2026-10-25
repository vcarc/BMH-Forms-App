"""Dashboard HTTP filtering, rendered scores and professional data isolation."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

from flask import template_rendered
import pytest

from app.extensions import db
from app.models import Patient, FormResult
from app.services.time_service import TimeService


@pytest.fixture
def dashboard_records(confirmed_user, admin_user, monkeypatch):
    now = datetime(2026, 1, 15, 15, tzinfo=timezone.utc)
    monkeypatch.setattr(TimeService, 'get_current_utc', staticmethod(lambda: now))
    monkeypatch.setattr(TimeService, 'get_current_local',
                        staticmethod(lambda: TimeService.utc_to_local(now)))
    patients = []
    for label, owner in [('First', confirmed_user), ('Second', confirmed_user), ('Foreign', admin_user)]:
        patient = Patient(name=f'{label} Synthetic Patient',
                          email=f'{uuid4().hex}@example.test', professional_id=owner.id)
        db.session.add(patient)
        patients.append(patient)
    db.session.flush()
    records = {}
    for key, patient, form_name, status, age in [
        ('today', patients[0], 'form1', 'completed', 0),
        ('pending', patients[0], 'form2', 'pending', 0),
        ('cancelled', patients[0], 'form3', 'cancelled', 10),
        ('expired', patients[0], 'form4', 'expired', 40),
        ('second', patients[1], 'form1', 'completed', 2),
        ('foreign', patients[2], 'form1', 'completed', 0),
    ]:
        row = FormResult(patient_id=patient.id, user_identifier=patient.email,
                         professional_id=str(patient.professional_id), form_name=form_name,
                         submission_status=status, form_token=uuid4().hex,
                         created_at=now - timedelta(days=age))
        db.session.add(row)
        records[key] = row
    db.session.commit()
    return SimpleNamespace(patients=patients, rows=records)


@pytest.fixture
def dashboard_page(app_context, authenticated_client):
    def get(**query):
        contexts = []

        def rendered(sender, template, context, **extra):
            if template.name == 'dashboard/dashboard.html':
                contexts.append(context)

        with template_rendered.connected_to(rendered, app_context):
            response = authenticated_client.get('/dashboard/', query_string=query)
        assert response.status_code == 200
        assert response.cache_control.no_store is True
        assert len(contexts) == 1
        context = contexts[0]
        rows = [row for group in context['grouped_patients'] for row in group['tests']]
        return response.get_data(as_text=True), context, rows

    return get


@pytest.mark.parametrize('stale_session', [False, True], ids=['anonymous', 'deleted-user'])
def test_dashboard_requires_existing_authenticated_user(client, stale_session):
    if stale_session:
        with client.session_transaction() as session:
            session['user_id'] = 999999
            session['user_email'] = 'deleted@example.test'
    response = client.get('/dashboard/')
    assert response.status_code == 302
    assert response.location == '/login'


def test_dashboard_renders_owned_records_and_preserves_history(dashboard_page, dashboard_records):
    data = dashboard_records
    before = {row.id: (row.submission_status, row.form_token, row.created_at)
              for row in FormResult.query.all()}
    content, context, rows = dashboard_page()
    expected = {row.id for key, row in data.rows.items() if key != 'foreign'}
    assert {row['id'] for row in rows} == expected
    assert {row['status'] for row in rows} == {'completed', 'pending', 'cancelled', 'expired'}
    assert {patient['id'] for patient in context['patients']} == {
        str(data.patients[0].id), str(data.patients[1].id)}
    assert data.patients[0].name in content
    assert data.patients[1].name in content
    assert data.patients[2].name not in content
    assert data.patients[2].email not in content
    db.session.expire_all()
    assert {row.id: (row.submission_status, row.form_token, row.created_at)
            for row in FormResult.query.all()} == before


def test_dashboard_request_filters_select_exact_records(dashboard_page, dashboard_records):
    data = dashboard_records
    cases = [
        ({'patient_id': str(data.patients[1].id)}, {'second'}),
        ({'patient_id': str(data.patients[2].id)}, set()),
        ({'form_name': 'form2'}, {'pending'}),
        ({'date_range': 'today'}, {'today', 'pending'}),
        ({'date_range': 'week'}, {'today', 'pending', 'second'}),
        ({'date_range': 'month'}, {'today', 'pending', 'second', 'cancelled'}),
        ({'status': 'completed'}, {'today', 'second'}),
        ({'status': 'pending'}, {'pending'}),
        ({'status': 'cancelled'}, {'cancelled'}),
        ({'status': 'expired'}, {'expired'}),
        ({'patient_id': str(data.patients[0].id), 'form_name': 'form1',
          'status': 'completed', 'date_range': 'today'}, {'today'}),
        ({'patient_id': str(data.patients[1].id), 'form_name': 'form1',
          'status': 'pending', 'date_range': 'today'}, set()),
    ]
    for query, expected in cases:
        content, context, rows = dashboard_page(**query)
        assert {row['id'] for row in rows} == {data.rows[key].id for key in expected}, query
        for parameter, context_key in [('patient_id', 'selected_patient_id'),
                                       ('form_name', 'selected_form_name'),
                                       ('status', 'status'), ('date_range', 'date_range')]:
            if parameter in query:
                assert context[context_key] == query[parameter]


def test_invalid_filters_use_safe_defaults_without_exposing_foreign_results(dashboard_page, dashboard_records):
    data = dashboard_records
    content, context, rows = dashboard_page(form_name='invalid', status='invalid', date_range='invalid')
    assert {row['id'] for row in rows} == {row.id for key, row in data.rows.items() if key != 'foreign'}
    assert context['selected_form_name'] is None
    assert context['status'] is None
    assert context['date_range'] == 'all'
    for patient_id in ('999999', 'not-an-id'):
        content, context, rows = dashboard_page(patient_id=patient_id)
        assert rows == []
        assert data.patients[2].email not in content


def test_dashboard_form1_score_recalculation(authenticated_client, app_context, confirmed_user):
    """Persisted answers must reach the rendered dashboard with real scores."""
    import json
    from flask import template_rendered

    patient = Patient(name="Scored patient", email="recalc@example.test", professional_id=confirmed_user.id)
    db.session.add(patient)
    db.session.flush()
    result = FormResult(
        patient_id=patient.id, user_identifier=patient.email, form_name="form1",
        professional_id=str(confirmed_user.id), submission_status="completed",
        form_data=json.dumps({str(q): "3" for q in range(1, 33)}),
    )
    db.session.add(result)
    db.session.commit()
    captured = []

    def rendered(sender, template, context, **extra):
        if "grouped_patients" in context:
            captured.append(context)

    with template_rendered.connected_to(rendered, app_context):
        response = authenticated_client.get("/dashboard/")
    assert response.status_code == 200
    assert patient.name in response.get_data(as_text=True)
    assert len(captured) == 1
    rows = [row for group in captured[0]["grouped_patients"] for row in group["tests"]]
    assert [row["id"] for row in rows] == [result.id]
    assert rows[0]["score_data"]["readiness_score"] == 6
    assert rows[0]["score_data"]["stage"]["name"] == "Pré-Contemplação"
