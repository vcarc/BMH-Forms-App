"""
Test form replacement functionality when new forms are sent.
"""

import pytest
from flask import url_for
from app.models import Patient, FormResult, UserResponse
from app.services.form_status_service import FormStatusService


class TestFormReplacement:
    """Test that pending forms are replaced when new forms are sent."""

    def test_create_forms_replaces_existing_pending(self, app, client, app_context):
        """Test that creating new forms cancels existing pending forms."""
        with app.app_context():
            # Create professional
            from app.models import User
            professional = User(
                email='test_prof@test.com',
                cpf='11111111111',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            db.session.add(professional)
            db.session.commit()

            # Create patient
            patient = Patient(
                name='Test Patient',
                email='test_patient@test.com',
                professional_id=professional.id,
                form_token='test_token_123'
            )
            db.session.add(patient)
            db.session.commit()

            # Create initial form1 (pending)
            service = FormStatusService()
            success, tokens, error = service.create_forms_for_patient(
                patient.id, ['form1'], professional.id
            )
            assert success is True
            initial_token = tokens[0]

            # Verify form1 is pending
            form_result = FormResult.query.filter_by(
                patient_id=patient.id,
                form_name='form1',
                submission_status='pending'
            ).first()
            assert form_result is not None
            assert form_result.form_token == initial_token

            # Create new form1 (should replace the existing one)
            success, new_tokens, error = service.create_forms_for_patient(
                patient.id, ['form1'], professional.id
            )
            assert success is True
            new_token = new_tokens[0]

            # Verify old form is cancelled
            old_form_result = FormResult.query.filter_by(
                form_token=initial_token
            ).first()
            assert old_form_result is not None
            assert old_form_result.submission_status == 'cancelled'

            # Verify new form is pending
            new_form_result = FormResult.query.filter_by(
                form_token=new_token
            ).first()
            assert new_form_result is not None
            assert new_form_result.submission_status == 'pending'

            # Verify old token is invalid
            is_valid, error_msg, _ = service.validate_form_instance_access(initial_token)
            assert is_valid is False
            assert "Link expirado ou inválido" in error_msg

            # Verify new token is valid
            is_valid, error_msg, _ = service.validate_form_instance_access(new_token)
            assert is_valid is True

    def test_resend_forms_replaces_existing_pending(self, app, client, app_context):
        """Test that resending forms cancels existing pending forms."""
        with app.app_context():
            # Create professional
            from app.models import User
            professional = User(
                email='test_prof@test.com',
                cpf='11111111111',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            db.session.add(professional)
            db.session.commit()

            # Create patient
            patient = Patient(
                name='Test Patient',
                email='test_patient@test.com',
                professional_id=professional.id,
                form_token='test_token_123'
            )
            db.session.add(patient)
            db.session.commit()

            # Create initial form1 (pending)
            service = FormStatusService()
            success, tokens, error = service.create_forms_for_patient(
                patient.id, ['form1'], professional.id
            )
            assert success is True
            initial_token = tokens[0]

            # Cancel the form
            form_result = FormResult.query.filter_by(form_token=initial_token).first()
            form_result.submission_status = 'cancelled'
            db.session.commit()

            # Create a new pending form1 (should exist when we resend)
            success, new_tokens, error = service.create_forms_for_patient(
                patient.id, ['form1'], professional.id
            )
            assert success is True
            new_token = new_tokens[0]

            # Verify new form is pending
            new_form_result = FormResult.query.filter_by(form_token=new_token).first()
            assert new_form_result.submission_status == 'pending'

            # Resend the cancelled form (should replace the pending one)
            success, result_data, error = service.resend_cancelled_forms(
                [form_result.id], professional.id
            )
            assert success is True

            # Verify old pending form is cancelled
            old_pending_form = FormResult.query.filter_by(form_token=new_token).first()
            assert old_pending_form.submission_status == 'cancelled'

            # Verify cancelled form is now pending with new token
            resent_form = FormResult.query.get(form_result.id)
            assert resent_form.submission_status == 'pending'
            assert resent_form.form_token != initial_token

            # Verify old pending token is invalid
            is_valid, error_msg, _ = service.validate_form_instance_access(new_token)
            assert is_valid is False
            assert "Link expirado ou inválido" in error_msg

            # Verify new token is valid
            is_valid, error_msg, _ = service.validate_form_instance_access(resent_form.form_token)
            assert is_valid is True

    def test_multiple_forms_replacement(self, app, client, app_context):
        """Test that multiple forms are replaced correctly."""
        with app.app_context():
            # Create professional
            from app.models import User
            professional = User(
                email='test_prof@test.com',
                cpf='11111111111',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            db.session.add(professional)
            db.session.commit()

            # Create patient
            patient = Patient(
                name='Test Patient',
                email='test_patient@test.com',
                professional_id=professional.id,
                form_token='test_token_123'
            )
            db.session.add(patient)
            db.session.commit()

            # Create initial forms (pending)
            service = FormStatusService()
            success, tokens, error = service.create_forms_for_patient(
                patient.id, ['form1', 'form2'], professional.id
            )
            assert success is True
            initial_tokens = tokens

            # Verify forms are pending
            for token in initial_tokens:
                form_result = FormResult.query.filter_by(form_token=token).first()
                assert form_result.submission_status == 'pending'

            # Create new forms (should replace existing ones)
            success, new_tokens, error = service.create_forms_for_patient(
                patient.id, ['form1', 'form2'], professional.id
            )
            assert success is True

            # Verify old forms are cancelled
            for token in initial_tokens:
                form_result = FormResult.query.filter_by(form_token=token).first()
                assert form_result.submission_status == 'cancelled'

            # Verify new forms are pending
            for token in new_tokens:
                form_result = FormResult.query.filter_by(form_token=token).first()
                assert form_result.submission_status == 'pending'

            # Verify old tokens are invalid
            for token in initial_tokens:
                is_valid, error_msg, _ = service.validate_form_instance_access(token)
                assert is_valid is False
                assert "Link expirado ou inválido" in error_msg

            # Verify new tokens are valid
            for token in new_tokens:
                is_valid, error_msg, _ = service.validate_form_instance_access(token)
                assert is_valid is True

    def test_partial_form_replacement(self, app, client, app_context):
        """Test that only matching forms are replaced."""
        with app.app_context():
            # Create professional
            from app.models import User
            professional = User(
                email='test_prof@test.com',
                cpf='11111111111',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            db.session.add(professional)
            db.session.commit()

            # Create patient
            patient = Patient(
                name='Test Patient',
                email='test_patient@test.com',
                professional_id=professional.id,
                form_token='test_token_123'
            )
            db.session.add(patient)
            db.session.commit()

            # Create initial forms (pending)
            service = FormStatusService()
            success, tokens, error = service.create_forms_for_patient(
                patient.id, ['form1', 'form2', 'form3'], professional.id
            )
            assert success is True
            initial_tokens = tokens

            # Create new forms (only form1 and form2)
            success, new_tokens, error = service.create_forms_for_patient(
                patient.id, ['form1', 'form2'], professional.id
            )
            assert success is True

            # Get form names for each token
            form1_old = FormResult.query.filter_by(form_token=initial_tokens[0]).first()
            form2_old = FormResult.query.filter_by(form_token=initial_tokens[1]).first()
            form3_old = FormResult.query.filter_by(form_token=initial_tokens[2]).first()

            # Verify form1 and form2 are cancelled
            assert form1_old.submission_status == 'cancelled'
            assert form2_old.submission_status == 'cancelled'

            # Verify form3 is still pending (not replaced)
            assert form3_old.submission_status == 'pending'

            # Verify new form1 and form2 are pending
            for token in new_tokens:
                form_result = FormResult.query.filter_by(form_token=token).first()
                assert form_result.submission_status == 'pending'

    def test_form_replacement_via_dashboard(self, app, client, app_context):
        """Test form replacement when sending forms via dashboard."""
        with app.app_context():
            # Create professional
            from app.models import User
            professional = User(
                email='test_prof@test.com',
                cpf='11111111111',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            db.session.add(professional)
            db.session.commit()

            # Create patient
            patient = Patient(
                name='Test Patient',
                email='test_patient@test.com',
                professional_id=professional.id,
                form_token='test_token_123'
            )
            db.session.add(patient)
            db.session.commit()

            # Create initial form1 (pending)
            service = FormStatusService()
            success, tokens, error = service.create_forms_for_patient(
                patient.id, ['form1'], professional.id
            )
            assert success is True
            initial_token = tokens[0]

            # Simulate sending form via dashboard
            with client.session_transaction() as sess:
                sess['user_id'] = professional.id
                sess['user_email'] = professional.email

            # Send new form1 via dashboard
            response = client.post('/avaliacoes/', data={
                'form_type': 'existing_patient',
                'recipient_email': 'test_patient@test.com',
                'forms': ['form1'],
                'force_resend': 'true'
            })

            assert response.status_code == 302  # Should redirect

            # Verify old form is cancelled
            old_form_result = FormResult.query.filter_by(form_token=initial_token).first()
            assert old_form_result.submission_status == 'cancelled'

            # Verify new form is pending
            new_form_result = FormResult.query.filter_by(
                patient_id=patient.id,
                form_name='form1',
                submission_status='pending'
            ).first()
            assert new_form_result is not None
            assert new_form_result.form_token != initial_token 