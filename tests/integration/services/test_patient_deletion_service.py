"""
Integration tests for patient deletion and related-record cleanup.
"""

import pytest
from contextlib import nullcontext
from unittest.mock import patch
from app.services.patient_deletion_service import PatientDeletionService
from app.models import User, Patient, FormResult, UserResponse, OTPCode, ResultEmailLog
from app.extensions import db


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


    def test_delete_patients_for_professional_not_found(self, service, app_context):
        success, count, msg = service.delete_patients_for_professional(99999)
        assert success is False
        assert count == 0
        assert "not found" in msg.lower()

    def test_delete_patients_for_professional_no_patients(self, service, app_context, confirmed_user):
        success, count, msg = service.delete_patients_for_professional(confirmed_user.id)
        assert success is True
        assert count == 0
        assert "No patients" in msg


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


@pytest.mark.parametrize("method", ["delete_patient", "delete_patients_for_professional", "delete_patient_data_cascade"])
@pytest.mark.parametrize("commit_fails", [False, True], ids=["success", "rollback"])
def test_deletion_cleans_related_records_or_rolls_back(app_context, confirmed_user, method, commit_fails):
    from datetime import datetime, timedelta, timezone

    patient = Patient(name='Synthetic patient', email='children@example.test', professional_id=confirmed_user.id)
    db.session.add(patient)
    db.session.flush()
    form = FormResult(form_name='form1', user_identifier=patient.email, patient_id=patient.id,
                      professional_id=str(confirmed_user.id), share_id='synthetic-share')
    db.session.add(form)
    db.session.flush()
    log = ResultEmailLog(result_id=form.id, email=patient.email, professional_id=str(confirmed_user.id))
    otp = OTPCode(share_id=form.share_id, code='123456', email=patient.email,
                  expires_at=datetime.now(timezone.utc) + timedelta(hours=1))
    db.session.add_all([log, otp])
    db.session.commit()
    patient_id, form_id, log_id, otp_id = patient.id, form.id, log.id, otp.id
    arguments = {
        'delete_patient': (patient_id, confirmed_user.id),
        'delete_patients_for_professional': (confirmed_user.id,),
        'delete_patient_data_cascade': (patient_id,),
    }
    service = PatientDeletionService()
    with patch.object(db.session, 'commit', side_effect=RuntimeError('synthetic commit failure')) if commit_fails else nullcontext():
        result = getattr(service, method)(*arguments[method])
    success = result if isinstance(result, bool) else result[0]
    assert success is not commit_fails
    db.session.expire_all()
    for model, identifier in [(FormResult, form_id), (ResultEmailLog, log_id), (OTPCode, otp_id)]:
        assert (db.session.get(model, identifier) is not None) is commit_fails
    assert (db.session.get(Patient, patient_id) is not None) is (
        commit_fails or method == 'delete_patient_data_cascade')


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


def test_orphan_cleanup_preserves_self_evaluations_and_their_answers(app_context, confirmed_user):
    evaluation = FormResult(form_name='form1', user_identifier=confirmed_user.email,
                            professional_id=str(confirmed_user.id), patient_id=None,
                            form_token='valid-self-evaluation', submission_status='completed')
    orphan = FormResult(form_name='form1', user_identifier='orphan@example.test',
                        professional_id=str(confirmed_user.id), patient_id=999999,
                        form_token='orphan-evaluation')
    answer = UserResponse(form_name='form1', user_identifier=confirmed_user.email,
                          professional_id=str(confirmed_user.id), form_token=evaluation.form_token,
                          question_id=1, answer='3')
    # Legacy answers without a professional_id were previously retained when
    # their patient still exists. This fix must not broaden destructive cleanup.
    legacy_patient = Patient(name='Legacy patient', email='legacy@example.test', professional_id=confirmed_user.id)
    legacy_answer = UserResponse(form_name='form1', user_identifier=legacy_patient.email,
                                 professional_id=None, question_id=1, answer='2')
    db.session.add_all([evaluation, orphan, answer, legacy_patient, legacy_answer])
    db.session.commit()
    evaluation_id, orphan_id, answer_id, legacy_id = evaluation.id, orphan.id, answer.id, legacy_answer.id
    assert PatientDeletionService().cleanup_orphaned_records() == 1
    assert db.session.get(FormResult, orphan_id) is None
    assert db.session.get(FormResult, evaluation_id) is not None
    assert db.session.get(UserResponse, answer_id) is not None
    assert db.session.get(UserResponse, legacy_id) is not None
