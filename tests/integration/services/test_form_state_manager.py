"""Form-instance state is derived from FormResult rows, not legacy Patient CSV fields."""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from app.extensions import db
from app.models import FormResult, Patient
from app.services.form_status_service import FormStatusService


@pytest.fixture
def patient(app_context, confirmed_user):
    patient = Patient(name='Synthetic patient', email='state@example.test', professional_id=confirmed_user.id)
    db.session.add(patient)
    db.session.commit()
    return patient


def add_form(patient, name, token, status):
    form = FormResult(patient_id=patient.id, user_identifier=patient.email, form_name=name,
                      professional_id=str(patient.professional_id), form_token=token,
                      submission_status=status)
    db.session.add(form)
    db.session.commit()
    return form


def test_state_comes_from_form_instances(patient, confirmed_user):
    add_form(patient, 'form1', 'completed-1', 'completed')
    add_form(patient, 'form2', 'pending-2', 'pending')
    add_form(patient, 'form3', 'cancelled-3', 'cancelled')
    state = FormStatusService.get_patient_form_state(patient.id, confirmed_user.id)
    assert state['forms_in_progress'] == ['form2']
    assert state['forms_completed'] == ['form1']
    assert state['current_active_form'] == 'form2'
    assert not state['all_forms_completed']


def test_all_completed_state(patient, confirmed_user):
    add_form(patient, 'form1', 'done-1', 'completed')
    state = FormStatusService.get_patient_form_state(patient.id, confirmed_user.id)
    assert state['all_forms_completed']
    assert state['current_active_form'] is None
    assert state['progress']['is_complete']


def test_no_forms_state(patient, confirmed_user):
    state = FormStatusService.get_patient_form_state(patient.id, confirmed_user.id)
    assert state['forms_in_progress'] == []
    assert state['forms_completed'] == []
    assert state['current_active_form'] is None
    assert not state['all_forms_completed']


def test_completion_targets_only_requested_instance(patient):
    old = add_form(patient, 'form1', 'old-instance', 'pending')
    selected = add_form(patient, 'form1', 'new-instance', 'pending')
    service = FormStatusService()
    assert service.mark_form_completed(patient.id, 'form1', 'new-instance')
    db.session.refresh(old)
    db.session.refresh(selected)
    assert old.submission_status == 'pending'
    assert selected.submission_status == 'completed'
    assert not service.mark_form_completed(patient.id, 'form1', 'missing-instance')


def test_wrong_professional_cannot_access_instance(patient, confirmed_user):
    from app.blueprints.forms.validation import FormValidator
    add_form(patient, 'form1', 'owned-instance', 'pending')
    valid, error, context = FormValidator.validate_token_and_get_context('owned-instance', confirmed_user.id + 1, 'form1')
    assert not valid and error and context is None


def test_invalid_status_and_expired_instances_are_not_accessible(patient, app_context, monkeypatch):
    monkeypatch.setitem(app_context.config, 'FORM_LINK_EXPIRATION_HOURS', 24)
    now = datetime(2026, 1, 15, 12, tzinfo=timezone.utc)
    cutoff = now.replace(tzinfo=None) - timedelta(hours=24)
    cases = [
        ('cancelled', now.replace(tzinfo=None), False),
        ('expired', now.replace(tzinfo=None), False),
        ('pending', cutoff - timedelta(microseconds=1), False),
        ('pending', cutoff, True),
    ]
    for index, (status, created_at, expected) in enumerate(cases):
        token = f'access-instance-{index}'
        form = add_form(patient, 'form1', token, status)
        form.created_at = created_at
        db.session.commit()
        with patch('app.services.form_status_service.TimeService.get_current_utc', return_value=now):
            valid, error, context = FormStatusService().validate_form_instance_access(token)
        assert valid is expected, (status, created_at)
        if not expected:
            assert error and context is None
            if status == 'pending':
                assert db.session.get(FormResult, form.id).submission_status == 'cancelled'


def test_next_form_tracks_pending_instances(patient):
    add_form(patient, 'form1', 'next-1', 'completed')
    add_form(patient, 'form2', 'next-2', 'pending')
    service = FormStatusService()
    assert service.get_next_form(patient.id, 'form1') == 'form2'
    assert service.mark_form_completed(patient.id, 'form2', 'next-2')
    assert service.get_next_form(patient.id, 'form2') is None
