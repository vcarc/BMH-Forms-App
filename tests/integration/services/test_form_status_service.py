"""
Integration tests for form creation, access and lifecycle transitions.
Tests all form lifecycle operations including creation, resending, cancellation, and expiration.
"""

import pytest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from app.services.form_status_service import FormStatusService
from app.models import Patient, FormResult, User, UserResponse
from app.extensions import db


class TestFormStatusService:
    """Test cases for FormStatusService."""

    def setup_method(self):
        """Set up test fixtures."""
        self.service = FormStatusService()

    def test_create_forms_for_patient_success(self, app_context, confirmed_user):
        """Test successful form creation for patient."""
        # Create patient
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        # Create forms
        form_names = ['form1', 'form2']
        success, form_tokens, error = self.service.create_forms_for_patient(
            patient.id, form_names, confirmed_user.id
        )

        assert success == True
        assert len(form_tokens) == 2
        assert error == ""

        # Verify forms were created
        form_results = FormResult.query.filter_by(
            patient_id=patient.id,
            professional_id=str(confirmed_user.id)
        ).all()

        assert len(form_results) == 2
        assert form_results[0].form_name in form_names
        assert form_results[1].form_name in form_names
        assert all(fr.submission_status == 'pending' for fr in form_results)
        assert all(fr.form_token is not None for fr in form_results)

    def test_create_forms_for_patient_invalid_forms(self, app_context, confirmed_user):
        """Test form creation with invalid form names."""
        # Create patient
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        # Try to create forms with invalid names
        invalid_form_names = ['invalid_form', 'form5']
        success, form_tokens, error = self.service.create_forms_for_patient(
            patient.id, invalid_form_names, confirmed_user.id
        )

        assert success == False
        assert len(form_tokens) == 0
        assert error == "Formulário inválido."

    def test_create_forms_for_patient_nonexistent_patient(self, app_context, confirmed_user):
        """Test form creation for nonexistent patient."""
        form_names = ['form1']
        success, form_tokens, error = self.service.create_forms_for_patient(
            99999, form_names, confirmed_user.id  # Non-existent patient ID
        )

        assert success == False
        assert len(form_tokens) == 0
        assert error == "Paciente não encontrado."

    def test_create_forms_for_patient_replaces_existing_pending(self, app_context, confirmed_user):
        """Test that creating forms cancels existing pending forms."""
        # Create patient
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        # Create initial form
        initial_form = FormResult(
            form_name="form1",
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status="pending",
            form_token="old-token-123"
        )
        db.session.add(initial_form)
        db.session.commit()

        # Create new forms (should cancel the old one)
        form_names = ['form1', 'form2']
        success, form_tokens, error = self.service.create_forms_for_patient(
            patient.id, form_names, confirmed_user.id
        )

        assert success == True
        assert len(form_tokens) == 2

        assert FormResult.query.filter_by(form_token='old-token-123').first() is None
        pending = FormResult.query.filter_by(
            patient_id=patient.id, professional_id=str(confirmed_user.id),
            submission_status='pending').all()
        assert {form.form_name for form in pending} == {'form1', 'form2'}
        assert {form.form_token for form in pending} == set(form_tokens)
        assert len(set(form_tokens)) == 2

    def test_create_forms_for_patient_preserves_completed_forms(self, app_context, confirmed_user):
        """Test that creating forms preserves completed forms."""
        # Create patient
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        # Create completed form
        completed_form = FormResult(
            form_name="form1",
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status="completed",
            form_token="completed-token-123"
        )
        db.session.add(completed_form)
        db.session.commit()

        # Create new forms
        form_names = ['form2', 'form3']
        success, form_tokens, error = self.service.create_forms_for_patient(
            patient.id, form_names, confirmed_user.id
        )

        assert success == True
        assert len(form_tokens) == 2

        # Verify completed form is still completed
        db.session.refresh(completed_form)
        assert completed_form.submission_status == 'completed'

        # Verify new forms were created
        new_forms = FormResult.query.filter_by(
            patient_id=patient.id,
            professional_id=str(confirmed_user.id),
            submission_status="pending"
        ).all()

        assert len(new_forms) == 2

    def test_resend_cancelled_forms_success(self, app_context, confirmed_user):
        """Test successful resending of cancelled forms."""
        # Create patient
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        # Create cancelled form
        cancelled_form = FormResult(
            form_name="form1",
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status="cancelled",
            form_token="cancelled-token-123"
        )
        db.session.add(cancelled_form)
        db.session.commit()

        # Resend cancelled form
        success, result, error = self.service.resend_cancelled_forms(
            [cancelled_form.id], confirmed_user.id
        )

        assert success == True
        assert result is not None
        assert error == ""

        assert FormResult.query.filter_by(form_token='cancelled-token-123').first() is None
        pending = FormResult.query.filter_by(patient_id=patient.id, submission_status='pending').all()
        assert len(pending) == 1
        assert pending[0].form_name == 'form1'
        assert pending[0].form_token != 'cancelled-token-123'
        assert result['form_tokens'] == [pending[0].form_token]

    def test_resend_cancelled_forms_nonexistent_form(self, app_context, confirmed_user):
        """Test resending nonexistent form."""
        success, result, error = self.service.resend_cancelled_forms(
            [99999], confirmed_user.id  # Non-existent form ID
        )

        assert success == False
        assert result == {}
        assert error == "Nenhum formulário cancelado encontrado para reenvio."

    def test_resend_cancelled_forms_not_cancelled(self, app_context, confirmed_user):
        """Test resending form that is not cancelled."""
        # Create patient
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        # Create pending form
        pending_form = FormResult(
            form_name="form1",
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status="pending",
            form_token="pending-token-123"
        )
        db.session.add(pending_form)
        db.session.commit()

        # Try to resend pending form
        success, result, error = self.service.resend_cancelled_forms(
            [pending_form.id], confirmed_user.id
        )

        assert success == False
        assert result == {}
        assert error == "Nenhum formulário cancelado encontrado para reenvio."

    def test_cancel_form_success(self, app_context, confirmed_user):
        """Test successful form cancellation."""
        # Create patient
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        # Create pending form
        pending_form = FormResult(
            form_name="form1",
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status="pending",
            form_token="pending-token-123"
        )
        db.session.add(pending_form)
        db.session.commit()

        # Cancel form
        success, result, error = self.service.cancel_forms([pending_form.id], confirmed_user.id)

        assert success == True
        assert error == ""

        # Verify form was cancelled
        db.session.refresh(pending_form)
        assert pending_form.submission_status == 'cancelled'

    def test_cancel_form_nonexistent_form(self, app_context, confirmed_user):
        """Test cancelling nonexistent form."""
        success, result, error = self.service.cancel_forms([99999], confirmed_user.id)

        assert success is False
        assert "cancelado" in error.lower() or "not found" in error.lower() or "não encontrado" in error.lower()

    def test_cancel_form_already_completed(self, app_context, confirmed_user):
        """Test cancelling already completed form."""
        # Create patient
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        # Create completed form
        completed_form = FormResult(
            form_name="form1",
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status="completed",
            form_token="completed-token-123"
        )
        db.session.add(completed_form)
        db.session.commit()

        # Try to cancel completed form
        success, result, error = self.service.cancel_forms([completed_form.id], confirmed_user.id)

        assert success is False
        assert "cancelado" in error.lower() or "pendente" in error.lower() or "completed" in error.lower()

    def test_delete_form_success(self, app_context, confirmed_user):
        """Test successful form deletion."""
        # Create patient
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        # Create form
        form = FormResult(
            form_name="form1",
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status="pending",
            form_token="delete-token-123"
        )
        db.session.add(form)
        db.session.commit()

        form_id = form.id

        # Delete form
        success, result, error = self.service.delete_forms([form_id], confirmed_user.id)

        assert success == True
        assert error == ""

        # Verify form was deleted
        deleted_form = db.session.get(FormResult, form_id)
        assert deleted_form is None

    def test_delete_form_nonexistent_form(self, app_context, confirmed_user):
        """Test deleting nonexistent form."""
        success, result, error = self.service.delete_forms([99999], confirmed_user.id)

        assert success == False
        assert error == "Nenhum formulário encontrado para excluir."

    def test_expire_old_forms_success(self, app_context, confirmed_user):
        """Test successful expiration of old forms."""
        # Create patient
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        # Create old pending form (169 hours ago - older than 7 days)
        old_date = datetime.utcnow() - timedelta(hours=169)
        old_form = FormResult(
            form_name="form1",
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status="pending",
            form_token="old-token-123",
            created_at=old_date
        )

        # Create recent pending form (12 hours ago - within 7 days)
        recent_date = datetime.utcnow() - timedelta(hours=12)
        recent_form = FormResult(
            form_name="form2",
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status="pending",
            form_token="recent-token-123",
            created_at=recent_date
        )

        db.session.add_all([old_form, recent_form])
        db.session.commit()

        # Expire old forms (uses config default: 168 hours = 7 days)
        success, expired_count, error = self.service.expire_old_forms()

        assert success == True
        assert expired_count == 1
        assert error == ""

        # Verify old form was expired
        db.session.refresh(old_form)
        assert old_form.submission_status == 'cancelled'

        # Verify recent form was not expired
        db.session.refresh(recent_form)
        assert recent_form.submission_status == 'pending'

    def test_expire_old_forms_custom_hours(self, app_context, confirmed_user):
        """Test expiration with custom hours."""
        # Create patient
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        # Create form (2 hours ago)
        old_date = datetime.utcnow() - timedelta(hours=2)
        form = FormResult(
            form_name="form1",
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status="pending",
            form_token="test-token-123",
            created_at=old_date
        )
        db.session.add(form)
        db.session.commit()

        # Expire forms older than 1 hour
        success, expired_count, error = self.service.expire_old_forms(hours=1)

        assert success == True
        assert expired_count == 1
        assert error == ""

        # Verify form was expired
        db.session.refresh(form)
        assert form.submission_status == 'cancelled'

    def test_expire_old_forms_preserves_completed(self, app_context, confirmed_user):
        """Test that expiration preserves completed forms."""
        # Create patient
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        # Create old completed form (older than expiration time)
        old_date = datetime.utcnow() - timedelta(hours=169)
        completed_form = FormResult(
            form_name="form1",
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status="completed",
            form_token="completed-token-123",
            created_at=old_date
        )
        db.session.add(completed_form)
        db.session.flush()  # Get form ID

        # Create UserResponse records to make it a properly completed form
        # (forms without UserResponse records are considered incorrectly completed)
        for question_id in range(1, 6):  # Add 5 responses for form1
            user_response = UserResponse(
                user_identifier=patient.email,
                form_name="form1",
                question_id=question_id,
                answer="3",
                professional_id=str(confirmed_user.id),
                form_token="completed-token-123"
            )
            db.session.add(user_response)
        db.session.commit()

        # Expire old forms (uses config default: 168 hours = 7 days)
        # Completed forms with UserResponse records should be preserved regardless of age
        success, expired_count, error = self.service.expire_old_forms()

        assert success == True
        assert expired_count == 0  # No forms should be expired

        # Verify completed form is still completed
        db.session.refresh(completed_form)
        assert completed_form.submission_status == 'completed'

    def test_expire_old_forms_cancels_completed_without_user_response(self, app_context, confirmed_user):
        """Completed forms with no UserResponse records are cancelled after cutoff (script/imported data bug)."""
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        old_date = datetime.utcnow() - timedelta(hours=169)
        completed_no_responses = FormResult(
            form_name="form1",
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status="completed",
            form_token="no-responses-token",
            created_at=old_date
        )
        db.session.add(completed_no_responses)
        db.session.commit()
        success, expired_count, error = self.service.expire_old_forms()
        assert success is True
        assert expired_count == 1
        db.session.refresh(completed_no_responses)
        assert completed_no_responses.submission_status == "cancelled"

    def test_cleanup_deletes_only_cancelled_forms_older_than_cutoff(self, app_context, confirmed_user, sample_patient):
        now = datetime(2026, 1, 15, 12, tzinfo=timezone.utc)
        cutoff = now - timedelta(hours=48)
        cases = [
            ('old-cancelled', 'cancelled', cutoff - timedelta(microseconds=1)),
            ('at-cutoff', 'cancelled', cutoff),
            ('recent-cancelled', 'cancelled', now - timedelta(hours=24)),
            ('old-pending', 'pending', cutoff - timedelta(hours=1)),
            ('old-completed', 'completed', cutoff - timedelta(hours=1)),
        ]
        forms = []
        for token, status, created_at in cases:
            form = FormResult(
                form_name='form1', user_identifier=sample_patient.email,
                professional_id=str(confirmed_user.id), patient_id=sample_patient.id,
                submission_status=status, form_token=token, created_at=created_at)
            db.session.add(form)
            forms.append(form)
        db.session.commit()
        identifiers = [(form.id, status) for form, (_, status, _) in zip(forms, cases)]
        with patch('app.services.form_status_service.TimeService.get_current_utc', return_value=now):
            assert self.service.delete_old_cancelled_forms(hours=48) == (True, 1, '')
        assert db.session.get(FormResult, identifiers[0][0]) is None
        for identifier, status in identifiers[1:]:
            assert db.session.get(FormResult, identifier).submission_status == status

    def test_cleanup_expired_forms_success(self, app_context, confirmed_user):
        """Test successful cleanup of expired forms."""
        # Create patient
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        # Create expired form (older than 48 hours)
        from datetime import timedelta
        from app.services.time_service import TimeService
        old_time = TimeService.get_current_utc() - timedelta(hours=50)
        expired_form = FormResult(
            form_name="form1",
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status="expired",
            form_token="expired-token-123",
            created_at=old_time
        )

        # Create pending form
        pending_form = FormResult(
            form_name="form2",
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status="pending",
            form_token="pending-token-123"
        )

        db.session.add_all([expired_form, pending_form])
        db.session.commit()

        expired_form_id = expired_form.id
        pending_form_id = pending_form.id

        # Cleanup expired forms
        success, cleaned_count, error = self.service.cleanup_expired_forms()

        assert success == True
        assert cleaned_count == 1
        assert error == ""

        # Verify expired form was converted to cancelled
        converted_form = db.session.get(FormResult, expired_form_id)
        assert converted_form is not None
        assert converted_form.submission_status == 'cancelled'

        # Verify pending form was preserved
        remaining_form = db.session.get(FormResult, pending_form_id)
        assert remaining_form is not None
        assert remaining_form.submission_status == 'pending'

    def test_get_patient_forms_success(self, app_context, confirmed_user):
        """Test getting patient forms."""
        # Create patient
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        # Create forms with different statuses
        forms = [
            FormResult(
                form_name="form1",
                user_identifier=patient.email,
                professional_id=str(confirmed_user.id),
                patient_id=patient.id,
                submission_status="pending",
                form_token="pending-token-123"
            ),
            FormResult(
                form_name="form2",
                user_identifier=patient.email,
                professional_id=str(confirmed_user.id),
                patient_id=patient.id,
                submission_status="completed",
                form_token="completed-token-123"
            ),
            FormResult(
                form_name="form3",
                user_identifier=patient.email,
                professional_id=str(confirmed_user.id),
                patient_id=patient.id,
                submission_status="cancelled",
                form_token="cancelled-token-123"
            )
        ]

        db.session.add_all(forms)
        db.session.commit()

        # Get all forms
        all_forms = self.service.get_patient_forms(patient.id)
        assert len(all_forms['pending']) == 1
        assert len(all_forms['completed']) == 1
        assert len(all_forms['cancelled']) == 1
        assert len(all_forms['expired']) == 0

        # Check pending forms
        assert all_forms['pending'][0]['form_name'] == 'form1'

        # Check completed forms
        assert all_forms['completed'][0]['form_name'] == 'form2'

        # Check cancelled forms
        assert all_forms['cancelled'][0]['form_name'] == 'form3'

    def test_get_patient_forms_nonexistent_patient(self, app_context, confirmed_user):
        """Test getting forms for nonexistent patient."""
        forms = self.service.get_patient_forms(99999)
        assert forms == {'pending': [], 'completed': [], 'cancelled': [], 'expired': []}

    def test_database_failure_returns_error_without_creating_forms(self, app_context, confirmed_user):
        professional_id = confirmed_user.id
        with patch.object(db.session, 'get', side_effect=RuntimeError('Synthetic database error')) as get:
            success, tokens, error = self.service.create_forms_for_patient(1, ['form1'], professional_id)
        get.assert_called_once_with(Patient, 1)
        assert success is False
        assert tokens == []
        assert error == 'Não foi possível criar os formulários. Tente novamente.'
        assert FormResult.query.count() == 0

    def test_get_session_progress_single_batch(self, app_context, confirmed_user):
        """Test session progress with all forms in same batch."""
        # Create patient
        patient = Patient(
            name="Test Patient",
            email="session_test@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        # Create 3 forms in same batch
        now = datetime.utcnow()
        form_results = []
        for i, form_name in enumerate(['form1', 'form2', 'form3']):
            form_result = FormResult(
                patient_id=patient.id,
                form_name=form_name,
                professional_id=str(confirmed_user.id),
                user_identifier=patient.email,
                submission_status='completed' if i == 0 else 'pending',  # First form completed
                form_token=f'token_{form_name}',
                created_at=now  # Same timestamp = same batch
            )
            db.session.add(form_result)
            form_results.append(form_result)
        db.session.commit()

        # Test progress after completing form1
        progress = self.service.get_session_progress(patient.id, 'token_form1')

        # Should show 1/3 (only counting same-batch forms)
        assert progress['completed'] == 1
        assert progress['total'] == 3
        assert progress['remaining'] == 2

    def test_get_session_progress_cross_batch(self, app_context, confirmed_user):
        """Test session progress with next form from different batch - THE KEY FIX!"""
        # Create patient
        patient = Patient(
            name="Test Patient Cross",
            email="cross_batch@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        # Batch 1: form1 (completed), form2 (pending)
        batch1_time = datetime.utcnow()
        form1 = FormResult(
            patient_id=patient.id,
            form_name='form1',
            professional_id=str(confirmed_user.id),
            user_identifier=patient.email,
            submission_status='completed',
            form_token='token_form1_batch1',
            created_at=batch1_time
        )
        form2 = FormResult(
            patient_id=patient.id,
            form_name='form2',
            professional_id=str(confirmed_user.id),
            user_identifier=patient.email,
            submission_status='pending',
            form_token='token_form2_batch1',
            created_at=batch1_time
        )
        db.session.add_all([form1, form2])
        db.session.commit()

        # Batch 2 (sent later): form3 (just completed)
        batch2_time = datetime.utcnow() + timedelta(hours=1)
        form3 = FormResult(
            patient_id=patient.id,
            form_name='form3',
            professional_id=str(confirmed_user.id),
            user_identifier=patient.email,
            submission_status='completed',
            form_token='token_form3_batch2',
            created_at=batch2_time
        )
        db.session.add(form3)
        db.session.commit()

        # Test progress after completing form3
        # Should include form2 from batch1 since it will be shown next
        progress = self.service.get_session_progress(patient.id, 'token_form3_batch2')

        # Should show 1/2 (1 completed in batch2, but 2 total including pending form2)
        assert progress['completed'] == 1
        assert progress['total'] == 2  # This is the KEY fix!
        assert progress['remaining'] == 1

    def test_get_session_progress_no_next_form(self, app_context, confirmed_user):
        """Test session progress when all forms are completed."""
        # Create patient
        patient = Patient(
            name="Test Patient Complete",
            email="complete@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        # Create single completed form
        now = datetime.utcnow()
        form_result = FormResult(
            patient_id=patient.id,
            form_name='form1',
            professional_id=str(confirmed_user.id),
            user_identifier=patient.email,
            submission_status='completed',
            form_token='token_final',
            created_at=now
        )
        db.session.add(form_result)
        db.session.commit()

        # Test progress
        progress = self.service.get_session_progress(patient.id, 'token_final')

        # Should show 1/1 (no pending forms to include)
        assert progress['completed'] == 1
        assert progress['total'] == 1
        assert progress['remaining'] == 0

    def test_get_session_progress_invalid_token(self, app_context, confirmed_user):
        """Test session progress with invalid token (fallback)."""
        # Create patient
        patient = Patient(
            name="Test Patient Invalid",
            email="invalid@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        # Test with non-existent token
        progress = self.service.get_session_progress(patient.id, 'invalid_token')

        # Should return fallback 1/1
        assert progress['completed'] == 1
        assert progress['total'] == 1
        assert progress['remaining'] == 0

    def test_create_forms_for_professional_success(self, app_context, confirmed_user):
        """Test create_forms_for_professional creates self-evaluation forms and returns tokens."""
        success, form_tokens, msg = self.service.create_forms_for_professional(
            confirmed_user.id, ['form1', 'form2']
        )
        assert success is True
        assert msg == ''
        assert len(form_tokens) == 2
        assert all(isinstance(t, str) and len(t) > 0 for t in form_tokens)
        created = FormResult.query.filter_by(
            professional_id=str(confirmed_user.id),
            patient_id=None,
        ).all()
        assert len(created) == 2
        assert {f.form_name for f in created} == {'form1', 'form2'}

    def test_create_forms_for_professional_professional_not_found(self, app_context):
        """Test create_forms_for_professional returns error when professional does not exist."""
        success, form_tokens, msg = self.service.create_forms_for_professional(99999, ['form1'])
        assert success is False
        assert form_tokens == []
        assert msg == 'Profissional não encontrado.'

    def test_create_forms_for_professional_invalid_form_name(self, app_context, confirmed_user):
        """Test create_forms_for_professional returns error for invalid form name."""
        success, form_tokens, msg = self.service.create_forms_for_professional(
            confirmed_user.id, ['form1', 'invalid_form']
        )
        assert success is False
        assert form_tokens == []
        assert msg == 'Formulário inválido.'

    def test_form_result_to_dict_include_token(self, app_context, confirmed_user):
        """Test FormStatusService.form_result_to_dict with include_token=True."""
        fr = FormResult(
            form_name='form1',
            user_identifier='u@x-com.example.test',
            professional_id=str(confirmed_user.id),
            submission_status='pending',
            form_token='tk123',
        )
        db.session.add(fr)
        db.session.commit()
        d = FormStatusService.form_result_to_dict(fr, include_token=True)
        assert d['form_name'] == 'form1'
        assert d['short_id'] == fr.short_id
        assert d.get('form_token') == 'tk123'
        public = FormStatusService.form_result_to_dict(fr, include_token=False)
        assert 'form_token' not in public
        assert public == {key: value for key, value in d.items() if key != 'form_token'}

    def test_validate_form_access_patient_not_found(self, app_context):
        """Test validate_form_access returns False when patient does not exist."""
        valid, msg = self.service.validate_form_access(99999, 'form1')
        assert valid is False
        assert 'not found' in msg.lower() or 'Patient' in msg

    def test_validate_form_access_form_not_found(self, app_context, confirmed_user):
        """Test validate_form_access returns False when form does not exist for patient."""
        patient = Patient(
            name='P',
            email='p@x-com.example.test',
            professional_id=confirmed_user.id,
        )
        db.session.add(patient)
        db.session.commit()
        valid, msg = self.service.validate_form_access(patient.id, 'form1')
        assert valid is False
        assert 'not found' in msg.lower() or 'Form' in msg

    def test_validate_form_access_pending_ok(self, app_context, confirmed_user):
        """Test validate_form_access returns True for pending form."""
        patient = Patient(
            name='P',
            email='p@x-com.example.test',
            professional_id=confirmed_user.id,
        )
        db.session.add(patient)
        db.session.commit()
        fr = FormResult(
            form_name='form1',
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status='pending',
        )
        db.session.add(fr)
        db.session.commit()
        valid, msg = self.service.validate_form_access(patient.id, 'form1')
        assert valid is True
        assert msg == ''

    def test_validate_form_access_completed_returns_error(self, app_context, confirmed_user):
        """Test validate_form_access returns False for completed form."""
        patient = Patient(
            name='P',
            email='p2@x-com.example.test',
            professional_id=confirmed_user.id,
        )
        db.session.add(patient)
        db.session.commit()
        fr = FormResult(
            form_name='form1',
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status='completed',
        )
        db.session.add(fr)
        db.session.commit()
        valid, msg = self.service.validate_form_access(patient.id, 'form1')
        assert valid is False
        assert 'completed' in msg.lower()

    def test_get_patient_form_names_returns_by_status(self, app_context, confirmed_user):
        """Test get_patient_form_names returns form names grouped by status."""
        patient = Patient(
            name='P',
            email='p3@x-com.example.test',
            professional_id=confirmed_user.id,
        )
        db.session.add(patient)
        db.session.commit()
        for form_name, status in [('form1', 'pending'), ('form2', 'completed')]:
            db.session.add(FormResult(
                form_name=form_name,
                user_identifier=patient.email,
                professional_id=str(confirmed_user.id),
                patient_id=patient.id,
                submission_status=status,
            ))
        db.session.commit()
        names = self.service.get_patient_form_names(patient.id)
        assert 'pending' in names
        assert 'completed' in names
        assert 'cancelled' in names
        assert 'expired' in names
        assert isinstance(names['pending'], list)
        assert isinstance(names['completed'], list)
        assert 'form1' in names['pending']
        assert 'form2' in names['completed']
