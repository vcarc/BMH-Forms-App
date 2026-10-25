"""
Integration tests for DataValidationService.
"""

import pytest
from app.services.admin_service import AdminService
from app.services.data_validation_service import DataValidationService
from app.services.patient_deletion_service import PatientDeletionService
from app.models import User, Patient, FormResult, UserResponse, OTPCode, ResultEmailLog
from app.extensions import db


@pytest.mark.services
class TestDataValidationService:
    """Test DataValidationService."""

    @pytest.fixture
    def service(self):
        return DataValidationService()

    def test_validate_patient_data_integrity_empty_db(self, service, app_context):
        issues = service.validate_patient_data_integrity()
        assert isinstance(issues, list)
        assert len(issues) == 0

    def test_validate_patient_form_consistency_patient_not_found(self, service, app_context):
        issues = service.validate_patient_form_consistency(99999)
        assert len(issues) == 1
        assert "not found" in issues[0].lower()

    def test_validate_patient_form_consistency_ok(self, service, app_context, confirmed_user, sample_patient):
        issues = service.validate_patient_form_consistency(sample_patient.id)
        assert issues == []
        record = FormResult(
            form_name="form1", patient_id=sample_patient.id,
            professional_id=str(confirmed_user.id + 1), user_identifier="mismatch@example.test",
        )
        db.session.add(record)
        db.session.commit()
        issues = service.validate_patient_form_consistency(sample_patient.id)
        assert len(issues) == 2
        assert any("professional_id" in issue for issue in issues)
        assert any("user_identifier" in issue for issue in issues)

    def test_repair_removes_orphan_and_preserves_valid_records(self, service, app_context, confirmed_user, sample_patient):
        valid = FormResult(
            form_name="form1", patient_id=sample_patient.id,
            professional_id=str(confirmed_user.id), user_identifier=sample_patient.email,
        )
        orphan = FormResult(
            form_name="form1", patient_id=sample_patient.id + 1,
            professional_id=str(confirmed_user.id), user_identifier="orphan@example.test",
        )
        db.session.add_all([valid, orphan])
        db.session.commit()
        valid_id, orphan_id = valid.id, orphan.id
        counts = service.repair_data_inconsistencies()
        assert counts == {
            "orphaned_form_results": 1, "orphaned_patients": 0,
            "orphaned_user_responses": 0, "orphaned_otp_codes": 0,
            "orphaned_email_logs": 0,
        }
        assert db.session.get(FormResult, orphan_id) is None
        assert db.session.get(FormResult, valid_id) is not None
        assert db.session.get(Patient, sample_patient.id) is not None

    def test_get_data_integrity_report_structure(self, service, app_context):
        report = service.get_data_integrity_report()
        assert "total_patients" in report
        assert "total_form_results" in report
        assert "total_users" in report
        assert "integrity_issues" in report
        assert "issue_count" in report
        assert "status" in report
        assert report["status"] == "healthy"
        assert report["issue_count"] == 0

@pytest.mark.parametrize('service_class', [DataValidationService, PatientDeletionService, AdminService])
def test_orphan_cleanup_preserves_self_evaluations_and_their_answers(app_context, confirmed_user, service_class):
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
    service = service_class()
    if isinstance(service, AdminService):
        assert sum(service.repair_data_inconsistencies().values()) == 1
        assert service.validate_data_integrity() == []
    else:
        assert service.cleanup_orphaned_records() == 1
    assert db.session.get(FormResult, orphan_id) is None
    assert db.session.get(FormResult, evaluation_id) is not None
    assert db.session.get(UserResponse, answer_id) is not None
    assert db.session.get(UserResponse, legacy_id) is not None
