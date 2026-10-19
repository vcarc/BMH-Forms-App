"""
Unit tests for PatientDeletionService.
"""

import pytest
from app.services.patient_deletion_service import PatientDeletionService
from app.models import User, Patient, FormResult, UserResponse, OTPCode, ResultEmailLog
from app.extensions import db


@pytest.mark.services
class TestPatientDeletionService:
    """Test PatientDeletionService."""

    @pytest.fixture
    def service(self):
        return PatientDeletionService()

    def test_delete_patient_not_found(self, service, app_context):
        success, msg = service.delete_patient(99999, professional_id=1)
        assert success is False
        assert "not found" in msg.lower()

    def test_delete_patient_success(self, service, app_context, confirmed_user):
        patient = Patient(
            name="To Delete",
            email="delete@test-com.example.test",
            professional_id=confirmed_user.id,
        )
        db.session.add(patient)
        db.session.commit()
        pid, prof_id = patient.id, patient.professional_id
        success, msg = service.delete_patient(pid, prof_id)
        assert success is True
        assert db.session.get(Patient, pid) is None

    def test_delete_patient_with_form_results(self, service, app_context, confirmed_user):
        patient = Patient(
            name="With Results",
            email="withresults@test-com.example.test",
            professional_id=confirmed_user.id,
        )
        db.session.add(patient)
        db.session.commit()
        fr = FormResult(
            user_identifier=patient.email,
            form_name="form1",
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status="completed",
        )
        db.session.add(fr)
        db.session.commit()
        success, msg = service.delete_patient(patient.id, confirmed_user.id)
        assert success is True
        assert db.session.get(Patient, patient.id) is None
        assert FormResult.query.filter_by(patient_id=patient.id).count() == 0

    def test_delete_patients_for_professional_not_found(self, service, app_context):
        success, count, msg = service.delete_patients_for_professional(99999)
        assert success is False
        assert count == 0
        assert "not found" in msg.lower()

    def test_delete_patients_for_professional_no_patients(self, service, app_context, confirmed_user):
        success, count, msg = service.delete_patients_for_professional(confirmed_user.id)
        assert success is True
        assert count == 0
        assert "No patients" in msg or "0 patients" in msg or count == 0

    def test_delete_patient_data_cascade_patient_not_found(self, service, app_context):
        result = service.delete_patient_data_cascade(99999)
        assert result is False

    def test_delete_patient_data_cascade_success(self, service, app_context, confirmed_user):
        """Service deletes patient data by patient_id and removes UserResponses by patient email."""
        patient = Patient(
            name="Cascade Test",
            email="cascade@test-com.example.test",
            professional_id=confirmed_user.id,
        )
        db.session.add(patient)
        db.session.commit()
        db.session.add(UserResponse(
            user_identifier=patient.email,
            form_name="form1",
            question_id=1,
            answer="1",
            professional_id=str(confirmed_user.id),
        ))
        db.session.commit()
        result = service.delete_patient_data_cascade(patient.id)
        assert result is True
        assert UserResponse.query.filter_by(user_identifier=patient.email).count() == 0



def test_cascade_preserves_other_professionals_responses(app_context, confirmed_user):
    patient = Patient(name='Isolated patient', email='shared@example.test', professional_id=confirmed_user.id)
    db.session.add(patient)
    db.session.commit()
    own = UserResponse(user_identifier=patient.email, form_name='form1', question_id=1,
                       answer='2', professional_id=str(confirmed_user.id))
    other = UserResponse(user_identifier=patient.email, form_name='form1', question_id=1,
                         answer='3', professional_id='999')
    db.session.add_all([own, other])
    db.session.commit()
    other_id = other.id
    assert PatientDeletionService().delete_patient_data_cascade(patient.id)
    assert db.session.get(UserResponse, other_id) is not None
    assert UserResponse.query.filter_by(professional_id=str(confirmed_user.id)).count() == 0


def test_cascade_deletes_child_records_before_forms(app_context, confirmed_user):
    from datetime import datetime, timedelta
    patient = Patient(name='Cascade patient', email='children@example.test', professional_id=confirmed_user.id)
    db.session.add(patient)
    db.session.flush()
    form = FormResult(form_name='form1', user_identifier=patient.email, patient_id=patient.id,
                      professional_id=str(confirmed_user.id), share_id='synthetic-share')
    db.session.add(form)
    db.session.flush()
    db.session.add_all([
        ResultEmailLog(result_id=form.id, email=patient.email, professional_id=str(confirmed_user.id)),
        OTPCode(share_id=form.share_id, code='123456', email=patient.email,
                expires_at=datetime.utcnow() + timedelta(hours=1)),
    ])
    db.session.commit()
    form_id = form.id
    assert PatientDeletionService().delete_patient_data_cascade(patient.id)
    assert db.session.get(FormResult, form_id) is None
    assert ResultEmailLog.query.filter_by(result_id=form_id).count() == 0
    assert OTPCode.query.filter_by(share_id='synthetic-share').count() == 0


def test_cascade_missing_patient_returns_false(app_context):
    assert not PatientDeletionService().delete_patient_data_cascade(99999)


def test_delete_patient_rejects_another_professionals_patient(app_context, confirmed_user, sample_user):
    patient = Patient(name='Other owner', email='other-owner@example.test', professional_id=sample_user.id)
    db.session.add(patient)
    db.session.commit()
    patient_id = patient.id
    success, message = PatientDeletionService().delete_patient(patient_id, confirmed_user.id)
    assert success is False
    assert 'not found' in message
    assert db.session.get(Patient, patient_id).professional_id == sample_user.id
