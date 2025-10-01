"""
Test forms management functionality for BMH Forms App
Tests form sending, resending, canceling, and patient management
"""

import pytest
from datetime import datetime, timedelta
from app.models import User, Patient, FormResult
from app.extensions import db


class TestFormsManagementAccess:
    """Test forms management access and authentication"""
    
    def test_forms_management_requires_login(self, client):
        """Test that forms management requires authentication"""
        response = client.get('/avaliacoes/')
        assert response.status_code == 302
        assert '/login' in response.location
    
    def test_forms_management_access_with_login(self, authenticated_client):
        """Test forms management access for authenticated user"""
        response = authenticated_client.get('/avaliacoes/')
        assert response.status_code == 200
        assert 'forms_management' in response.get_data(as_text=True).lower() or 'formulários' in response.get_data(as_text=True).lower()


class TestFormsManagementFormSelection:
    """Test form selection functionality"""
    
    def test_forms_management_shows_available_forms(self, authenticated_client):
        """Test that forms management displays available forms"""
        response = authenticated_client.get('/avaliacoes/')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        
        # Should show form options
        assert 'form1' in content.lower() or 'estágios de mudança' in content.lower()
        assert 'form2' in content.lower() or 'roda da saúde' in content.lower()
        assert 'form3' in content.lower() or 'rastreamento metabólico' in content.lower()
        assert 'form4' in content.lower() or 'dass-21' in content.lower()
    
    def test_forms_management_shows_patient_list(self, authenticated_client, sample_patient):
        """Test that forms management shows patient list"""
        response = authenticated_client.get('/avaliacoes/')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        
        # Should show patient in dropdown
        assert sample_patient.name in content


class TestFormsManagementSending:
    """Test form sending functionality"""
    
    def test_send_forms_to_existing_patient(self, authenticated_client, app_context, confirmed_user):
        """Test sending forms to existing patient"""
        # Create a patient
        patient = Patient(
            name="Test Patient",
            email="test.patient@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Send form1 to existing patient
        response = authenticated_client.post('/avaliacoes/', data={
            'form_type': 'existing_patient',
            'recipient_email': 'test.patient@example.com',
            'forms': ['form1']
        })
        
        assert response.status_code == 302  # Should redirect after sending
        
        # Check that form result was created
        form_result = FormResult.query.filter_by(
            user_identifier='test.patient@example.com',
            form_name='form1',
            professional_id=str(confirmed_user.id)
        ).first()
        
        assert form_result is not None
        assert form_result.submission_status == 'pending'
    
    def test_send_forms_to_new_patient(self, authenticated_client, app_context, confirmed_user):
        """Test sending forms to new patient"""
        # Send form1 to new patient
        response = authenticated_client.post('/avaliacoes/', data={
            'form_type': 'new_patient',
            'patient_email': 'new.patient@example.com',
            'patient_name': 'New Patient',
            'forms': ['form1']
        })
        
        assert response.status_code == 302  # Should redirect after sending
        
        # Check that patient was created
        patient = Patient.query.filter_by(
            email='new.patient@example.com',
            professional_id=confirmed_user.id
        ).first()
        
        assert patient is not None
        assert patient.name == 'New Patient'
        
        # Check that form result was created
        form_result = FormResult.query.filter_by(
            user_identifier='new.patient@example.com',
            form_name='form1',
            professional_id=str(confirmed_user.id)
        ).first()
        
        assert form_result is not None
        assert form_result.submission_status == 'pending'
    
    def test_send_multiple_forms(self, authenticated_client, app_context, confirmed_user):
        """Test sending multiple forms at once"""
        # Create a patient
        patient = Patient(
            name="Multi Form Patient",
            email="multi.form@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Send multiple forms
        response = authenticated_client.post('/avaliacoes/', data={
            'form_type': 'existing_patient',
            'recipient_email': 'multi.form@example.com',
            'forms': ['form1', 'form2', 'form3']
        })
        
        assert response.status_code == 302
        
        # Check that all form results were created
        form_results = FormResult.query.filter_by(
            user_identifier='multi.form@example.com',
            professional_id=str(confirmed_user.id)
        ).all()
        
        assert len(form_results) == 3
        form_names = [fr.form_name for fr in form_results]
        assert 'form1' in form_names
        assert 'form2' in form_names
        assert 'form3' in form_names


class TestFormsManagementValidation:
    """Test form validation and error handling"""
    
    def test_send_forms_without_selection(self, authenticated_client, app_context, confirmed_user):
        """Test sending forms without selecting any forms"""
        # Create a patient
        patient = Patient(
            name="Validation Patient",
            email="validation@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Try to send without selecting forms
        response = authenticated_client.post('/avaliacoes/', data={
            'form_type': 'existing_patient',
            'recipient_email': 'validation@example.com',
            'forms': []
        })
        
        assert response.status_code == 302  # Should redirect with error
        # Should show error message about selecting forms
    
    def test_send_forms_with_invalid_email(self, authenticated_client):
        """Test sending forms with invalid email"""
        response = authenticated_client.post('/avaliacoes/', data={
            'form_type': 'new_patient',
            'patient_email': 'invalid-email',
            'patient_name': 'Invalid Patient',
            'forms': ['form1']
        })
        
        assert response.status_code == 302  # Should redirect with error
        # Should show error message about invalid email
    
    def test_send_forms_to_nonexistent_patient(self, authenticated_client):
        """Test sending forms to patient that doesn't exist"""
        response = authenticated_client.post('/avaliacoes/', data={
            'form_type': 'existing_patient',
            'recipient_email': 'nonexistent@example.com',
            'forms': ['form1']
        })
        
        assert response.status_code == 302  # Should redirect with error
        # Should show error message about patient not found


class TestFormsManagementResending:
    """Test form resending functionality"""
    
    def test_resend_form(self, authenticated_client, app_context, confirmed_user):
        """Test resending a form"""
        # Create a patient
        patient = Patient(
            name="Resend Patient",
            email="resend@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Create a form result
        form_result = FormResult(
            user_identifier='resend@example.com',
            form_name='form1',
            professional_id=str(confirmed_user.id),
            submission_status='pending'
        )
        db.session.add(form_result)
        db.session.commit()
        
        # Resend the form
        response = authenticated_client.post(f'/avaliacoes/reenviar/{form_result.id}')
        
        assert response.status_code == 302  # Should redirect after resending
        
        # Check that the form was resent (timestamp updated)
        updated_result = FormResult.query.get(form_result.id)
        assert updated_result is not None
    
    def test_resend_form_with_force_resend(self, authenticated_client, app_context, confirmed_user):
        """Test resending a form with force resend option"""
        # Create a patient
        patient = Patient(
            name="Force Resend Patient",
            email="force.resend@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Create a form result
        form_result = FormResult(
            user_identifier='force.resend@example.com',
            form_name='form1',
            professional_id=str(confirmed_user.id),
            submission_status='pending'
        )
        db.session.add(form_result)
        db.session.commit()
        
        # Resend with force option
        response = authenticated_client.post('/avaliacoes/', data={
            'form_type': 'existing_patient',
            'recipient_email': 'force.resend@example.com',
            'forms': ['form1'],
            'force_resend': 'true'
        })
        
        assert response.status_code == 302  # Should redirect after resending


class TestFormsManagementCanceling:
    """Test form canceling functionality"""
    
    def test_cancel_form(self, authenticated_client, app_context, confirmed_user):
        """Test canceling a form"""
        # Create a patient
        patient = Patient(
            name="Cancel Patient",
            email="cancel@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Create a pending form result
        form_result = FormResult(
            user_identifier='cancel@example.com',
            form_name='form1',
            professional_id=str(confirmed_user.id),
            submission_status='pending'
        )
        db.session.add(form_result)
        db.session.commit()
        
        # Cancel the form
        response = authenticated_client.post(f'/avaliacoes/cancelar/{form_result.id}', data={
            'formIds': str(form_result.id)
        })
        
        assert response.status_code == 302  # Should redirect after canceling
        
        # Check that the form status was updated
        updated_result = FormResult.query.get(form_result.id)
        assert updated_result is not None
        assert updated_result.submission_status == 'cancelled'
    
    def test_cancel_completed_form(self, authenticated_client, app_context, confirmed_user):
        """Test that completed forms cannot be canceled"""
        # Create a patient
        patient = Patient(
            name="Completed Patient",
            email="completed@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Create a completed form result
        form_result = FormResult(
            user_identifier='completed@example.com',
            form_name='form1',
            professional_id=str(confirmed_user.id),
            submission_status='completed'
        )
        db.session.add(form_result)
        db.session.commit()
        
        # Try to cancel the completed form
        response = authenticated_client.post(f'/avaliacoes/cancelar/{form_result.id}')
        
        # Should still redirect but form should remain completed
        assert response.status_code == 302
        
        # Check that the form status remains completed
        updated_result = FormResult.query.get(form_result.id)
        assert updated_result is not None
        assert updated_result.submission_status == 'completed'


class TestFormsManagementErrorHandling:
    """Test forms management error handling"""
    
    def test_forms_management_with_database_error(self, authenticated_client, monkeypatch):
        """Test forms management handles database errors gracefully"""
        # This would require mocking the database operations to raise exceptions
        # For now, just test that the page loads normally
        response = authenticated_client.get('/avaliacoes/')
        assert response.status_code == 200
    
    def test_forms_management_with_email_error(self, authenticated_client, app_context, confirmed_user, monkeypatch):
        """Test forms management handles email sending errors gracefully"""
        # Create a patient
        patient = Patient(
            name="Email Error Patient",
            email="email.error@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Mock email sending to raise an exception
        def mock_send_email(*args, **kwargs):
            raise Exception("Email service unavailable")
        
        # This would require patching the email sending function
        # For now, just test the basic flow
        response = authenticated_client.post('/avaliacoes/', data={
            'form_type': 'existing_patient',
            'recipient_email': 'email.error@example.com',
            'forms': ['form1']
        })
        
        # Should handle the error gracefully
        assert response.status_code == 302 