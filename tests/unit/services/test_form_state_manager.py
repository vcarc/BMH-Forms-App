"""
Unit tests for Form State Manager

Tests the FormStatusService class to ensure it correctly handles
all form state operations and edge cases.
"""

import pytest
from app.services.form_status_service import FormStatusService
from app.models import Patient, User, FormResult
from app.extensions import db


class TestFormStatusService:
    """Test cases for FormStatusService class."""
    
    def test_get_patient_form_state_single_form(self, app):
        """Test getting form state for a patient with a single form."""
        with app.app_context():
            # Create professional
            professional = User(
                email='test_prof@test.com',
                cpf='11111111111',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            db.session.add(professional)
            db.session.commit()
            
            # Create patient with single form
            patient = Patient(
                name='Test Patient',
                email='test_patient@test.com',
                professional_id=professional.id,
                form_token='test_token_123',
                forms_in_progress='form1',
                forms_completed=''
            )
            db.session.add(patient)
            db.session.commit()
            
            # Get form state
            form_state = FormStatusService.get_patient_form_state(patient.id, professional.id)
            
            # Verify results
            assert form_state['forms_in_progress'] == ['form1']
            assert form_state['forms_completed'] == []
            assert form_state['current_active_form'] == 'form1'
            assert form_state['progress']['current'] == 0
            assert form_state['progress']['total'] == 1
            assert form_state['progress']['is_complete'] is False
            assert form_state['all_forms_completed'] is False
    
    def test_get_patient_form_state_multiple_forms(self, app):
        """Test getting form state for a patient with multiple forms."""
        with app.app_context():
            # Create professional
            professional = User(
                email='test_prof@test.com',
                cpf='11111111111',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            db.session.add(professional)
            db.session.commit()
            
            # Create patient with multiple forms
            patient = Patient(
                name='Test Patient',
                email='test_patient@test.com',
                professional_id=professional.id,
                form_token='test_token_123',
                forms_in_progress='form1,form2,form3',
                forms_completed='form1'
            )
            db.session.add(patient)
            db.session.commit()
            
            # Get form state
            form_state = FormStatusService.get_patient_form_state(patient.id, professional.id)
            
            # Verify results
            assert form_state['forms_in_progress'] == ['form1', 'form2', 'form3']
            assert form_state['forms_completed'] == ['form1']
            assert form_state['current_active_form'] == 'form2'
            assert form_state['progress']['current'] == 1
            assert form_state['progress']['total'] == 3
            assert form_state['progress']['is_complete'] is False
            assert form_state['all_forms_completed'] is False
    
    def test_get_patient_form_state_all_completed(self, app):
        """Test getting form state when all forms are completed."""
        with app.app_context():
            # Create professional
            professional = User(
                email='test_prof@test.com',
                cpf='11111111111',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            db.session.add(professional)
            db.session.commit()
            
            # Create patient with all forms completed
            patient = Patient(
                name='Test Patient',
                email='test_patient@test.com',
                professional_id=professional.id,
                form_token='test_token_123',
                forms_in_progress='form1,form2',
                forms_completed='form1,form2'
            )
            db.session.add(patient)
            db.session.commit()
            
            # Get form state
            form_state = FormStatusService.get_patient_form_state(patient.id, professional.id)
            
            # Verify results
            assert form_state['forms_in_progress'] == ['form1', 'form2']
            assert form_state['forms_completed'] == ['form1', 'form2']
            assert form_state['current_active_form'] is None
            assert form_state['progress']['current'] == 2
            assert form_state['progress']['total'] == 2
            assert form_state['progress']['is_complete'] is True
            assert form_state['all_forms_completed'] is True
    
    def test_get_patient_form_state_no_forms(self, app):
        """Test getting form state when no forms are in progress."""
        with app.app_context():
            # Create professional
            professional = User(
                email='test_prof@test.com',
                cpf='11111111111',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            db.session.add(professional)
            db.session.commit()
            
            # Create patient with no forms
            patient = Patient(
                name='Test Patient',
                email='test_patient@test.com',
                professional_id=professional.id,
                form_token='test_token_123',
                forms_in_progress='',
                forms_completed=''
            )
            db.session.add(patient)
            db.session.commit()
            
            # Get form state
            form_state = FormStatusService.get_patient_form_state(patient.id, professional.id)
            
            # Verify results
            assert form_state['forms_in_progress'] == []
            assert form_state['forms_completed'] == []
            assert form_state['current_active_form'] is None
            assert form_state['progress']['current'] == 0
            assert form_state['progress']['total'] == 0
            assert form_state['progress']['is_complete'] is True
            assert form_state['all_forms_completed'] is True
    
    def test_get_patient_form_state_patient_not_found(self, app):
        """Test getting form state for non-existent patient."""
        with app.app_context():
            with pytest.raises(ValueError, match="Patient with ID 999 not found"):
                FormStatusService.get_patient_form_state(999, 1)
    
    def test_get_current_active_form(self, app):
        """Test getting current active form."""
        with app.app_context():
            # Create professional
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
            
            # Create FormResult records to simulate the form state
            # form1 is completed
            form1_result = FormResult(
                form_name='form1',
                user_identifier='test_patient@test.com',
                professional_id=str(professional.id),
                patient_id=patient.id,
                submission_status='completed',
                form_token='token_form1'
            )
            db.session.add(form1_result)
            
            # form2 is pending (should be the active form)
            form2_result = FormResult(
                form_name='form2',
                user_identifier='test_patient@test.com',
                professional_id=str(professional.id),
                patient_id=patient.id,
                submission_status='pending',
                form_token='token_form2'
            )
            db.session.add(form2_result)
            
            # form3 is pending
            form3_result = FormResult(
                form_name='form3',
                user_identifier='test_patient@test.com',
                professional_id=str(professional.id),
                patient_id=patient.id,
                submission_status='pending',
                form_token='token_form3'
            )
            db.session.add(form3_result)
            
            db.session.commit()
            
            # Get current active form
            service = FormStatusService()
            active_form = service.get_current_active_form(patient.id, professional.id)
            assert active_form == 'form2'
    
    def test_mark_form_completed_success(self, app):
        """Test successfully marking a form as completed."""
        with app.app_context():
            # Create professional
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
                form_token='test_token_123',
                forms_in_progress='form1,form2',
                forms_completed=''
            )
            db.session.add(patient)
            db.session.commit()
            
            # Mark form as completed
            result = FormStatusService.mark_form_completed(patient.id, 'form1', professional.id)
            assert result is True
            
            # Verify the form was marked as completed
            db.session.refresh(patient)
            assert patient.forms_completed == 'form1'
            assert patient.all_forms_completed is False
    
    def test_mark_form_completed_already_completed(self, app):
        """Test marking a form as completed when it's already completed."""
        with app.app_context():
            # Create professional
            professional = User(
                email='test_prof@test.com',
                cpf='11111111111',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            db.session.add(professional)
            db.session.commit()
            
            # Create patient with form already completed
            patient = Patient(
                name='Test Patient',
                email='test_patient@test.com',
                professional_id=professional.id,
                form_token='test_token_123',
                forms_in_progress='form1,form2',
                forms_completed='form1'
            )
            db.session.add(patient)
            db.session.commit()
            
            # Mark form as completed again
            result = FormStatusService.mark_form_completed(patient.id, 'form1', professional.id)
            assert result is True
            
            # Verify nothing changed
            db.session.refresh(patient)
            assert patient.forms_completed == 'form1'
    
    def test_mark_form_completed_all_forms_done(self, app):
        """Test marking the last form as completed sets all_forms_completed."""
        with app.app_context():
            # Create professional
            professional = User(
                email='test_prof@test.com',
                cpf='11111111111',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            db.session.add(professional)
            db.session.commit()
            
            # Create patient with one form left
            patient = Patient(
                name='Test Patient',
                email='test_patient@test.com',
                professional_id=professional.id,
                form_token='test_token_123',
                forms_in_progress='form1,form2',
                forms_completed='form1'
            )
            db.session.add(patient)
            db.session.commit()
            
            # Mark second form as completed
            result = FormStatusService.mark_form_completed(patient.id, 'form2', professional.id)
            assert result is True
            
            # Verify all forms are completed
            db.session.refresh(patient)
            assert patient.forms_completed == 'form1,form2'
            assert patient.all_forms_completed is True
    
    def test_mark_form_completed_invalid_form(self, app):
        """Test marking an invalid form as completed."""
        with app.app_context():
            # Create professional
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
                form_token='test_token_123',
                forms_in_progress='form1',
                forms_completed=''
            )
            db.session.add(patient)
            db.session.commit()
            
            # Try to mark invalid form as completed
            result = FormStatusService.mark_form_completed(patient.id, 'invalid_form', professional.id)
            assert result is False
    
    def test_mark_form_completed_patient_not_found(self, app):
        """Test marking form as completed for non-existent patient."""
        with app.app_context():
            result = FormStatusService.mark_form_completed(999, 'form1', 1)
            assert result is False
    
    def test_get_form_progress(self, app):
        """Test getting form progress."""
        with app.app_context():
            # Create professional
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
                form_token='test_token_123',
                forms_in_progress='form1,form2,form3',
                forms_completed='form1'
            )
            db.session.add(patient)
            db.session.commit()
            
            # Get progress
            progress = FormStatusService.get_form_progress(patient.id, professional.id)
            assert progress['current'] == 1
            assert progress['total'] == 3
            assert progress['is_complete'] is False
    
    def test_validate_form_sequence_valid(self, app):
        """Test validating a valid form sequence."""
        with app.app_context():
            # Create professional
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
                form_token='test_token_123',
                forms_in_progress='form1,form2',
                forms_completed=''
            )
            db.session.add(patient)
            db.session.commit()
            
            # Validate form sequence
            is_valid, error = FormStatusService.validate_form_sequence(patient.id, 'form1', professional.id)
            assert is_valid is True
            assert error == ""
    
    def test_validate_form_sequence_invalid_form(self, app):
        """Test validating an invalid form in sequence."""
        with app.app_context():
            # Create professional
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
                form_token='test_token_123',
                forms_in_progress='form1,form2',
                forms_completed=''
            )
            db.session.add(patient)
            db.session.commit()
            
            # Validate invalid form
            is_valid, error = FormStatusService.validate_form_sequence(patient.id, 'form3', professional.id)
            assert is_valid is False
            assert "not part of the current form sequence" in error
    
    def test_validate_form_sequence_invalid_form_name(self, app):
        """Test validating an invalid form name."""
        with app.app_context():
            # Create professional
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
                form_token='test_token_123',
                forms_in_progress='form1',
                forms_completed=''
            )
            db.session.add(patient)
            db.session.commit()
            
            # Validate invalid form name
            is_valid, error = FormStatusService.validate_form_sequence(patient.id, 'invalid_form', professional.id)
            assert is_valid is False
            assert "Invalid form name" in error
    
    def test_get_next_form(self, app):
        """Test getting the next form in sequence."""
        with app.app_context():
            # Create professional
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
                form_token='test_token_123',
                forms_in_progress='form1,form2,form3',
                forms_completed=''
            )
            db.session.add(patient)
            db.session.commit()
            
            # Get next form
            next_form = FormStatusService.get_next_form(patient.id, 'form1', professional.id)
            assert next_form == 'form2'
            
            # Get next form from last form
            next_form = FormStatusService.get_next_form(patient.id, 'form3', professional.id)
            assert next_form is None
    
    def test_get_next_form_not_in_sequence(self, app):
        """Test getting next form when current form is not in sequence."""
        with app.app_context():
            # Create professional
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
                form_token='test_token_123',
                forms_in_progress='form1,form2',
                forms_completed=''
            )
            db.session.add(patient)
            db.session.commit()
            
            # Get next form for form not in sequence
            next_form = FormStatusService.get_next_form(patient.id, 'form3', professional.id)
            assert next_form is None
    
    def test_formresult_not_found_scenario_fixed(self, app, client):
        """
        Test that the "FormResult not found" issue is fixed.
        
        This simulates the exact scenario that was failing:
        1. Professional sends multiple forms to patient
        2. Patient completes form1
        3. Patient leaves and returns later
        4. Patient tries to access form2
        5. Should work without "FormResult not found" error
        """
        with app.app_context():
            # Create professional
            professional = User(
                email='test_prof@test.com',
                cpf='11111111111',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            db.session.add(professional)
            db.session.commit()
            
            # Create patient with multiple forms
            patient = Patient(
                name='Test Patient',
                email='test_patient@test.com',
                professional_id=professional.id,
                form_token='test_token_123',
                forms_in_progress='form1,form2',
                forms_completed=''
            )
            db.session.add(patient)
            db.session.commit()
            
            # Create FormResult for form1 only (simulating the issue)
            form_result1 = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(professional.id),
                submission_status='pending'
            )
            db.session.add(form_result1)
            db.session.commit()
            
            # Simulate patient completing form1
            FormStatusService.mark_form_completed(patient.id, 'form1', professional.id)
            
            # Verify form1 is completed
            form_state = FormStatusService.get_patient_form_state(patient.id, professional.id)
            assert 'form1' in form_state['forms_completed']
            assert form_state['current_active_form'] == 'form2'
            
            # Now simulate patient returning later and trying to access form2
            # This should work without requiring a FormResult for form2
            is_valid, error = FormStatusService.validate_form_sequence(patient.id, 'form2', professional.id)
            assert is_valid is True, f"Form sequence validation failed: {error}"
            
            # Verify we can get the current active form
            active_form = FormStatusService.get_current_active_form(patient.id, professional.id)
            assert active_form == 'form2'
            
            # Verify we can get the next form from form1
            next_form = FormStatusService.get_next_form(patient.id, 'form1', professional.id)
            assert next_form == 'form2'
            
            # Test that the form state is consistent
            form_state = FormStatusService.get_patient_form_state(patient.id, professional.id)
            assert form_state['forms_in_progress'] == ['form1', 'form2']
            assert form_state['forms_completed'] == ['form1']
            assert form_state['current_active_form'] == 'form2'
            assert form_state['progress']['current'] == 1
            assert form_state['progress']['total'] == 2
            assert form_state['progress']['is_complete'] is False
            
            print("✅ FormResult not found scenario test passed - the issue is fixed!")
    
    def test_formresult_creation_update_logic(self, app):
        """Test that FormResult creation/update logic prevents duplicates"""
        with app.app_context():
            # Create professional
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
            
            # Test 1: Create new FormResult when none exists
            # Simulate the logic from forms_management/routes.py
            existing_result = FormResult.query.filter_by(
                user_identifier=patient.email,
                form_name='form1',
                professional_id=str(professional.id)
            ).order_by(FormResult.created_at.desc()).first()
            
            assert existing_result is None
            
            # Create new FormResult
            new_result = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(professional.id),
                submission_status='pending'
            )
            db.session.add(new_result)
            db.session.commit()
            
            # Verify new record was created
            assert new_result.id is not None
            assert new_result.submission_status == 'pending'
            
            # Test 2: Update existing FormResult instead of creating new one
            # Check for existing record again
            existing_result = FormResult.query.filter_by(
                user_identifier=patient.email,
                form_name='form1',
                professional_id=str(professional.id)
            ).order_by(FormResult.created_at.desc()).first()
            
            assert existing_result is not None
            assert existing_result.id == new_result.id
            
            # Update existing record (simulating resend logic)
            existing_result.submission_status = 'cancelled'
            db.session.commit()
            
            # Verify the same record was updated
            updated_result = FormResult.query.get(new_result.id)
            assert updated_result.submission_status == 'cancelled'
            
            # Test 3: Verify no duplicates exist
            all_results = FormResult.query.filter_by(
                user_identifier=patient.email,
                form_name='form1',
                professional_id=str(professional.id)
            ).all()
            
            assert len(all_results) == 1
            assert all_results[0].id == new_result.id
    
    def test_formresult_status_transitions_with_formstatemanager(self, app):
        """Test FormResult status transitions using FormStatusService methods"""
        with app.app_context():
            # Create professional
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
            
            # Create initial FormResult
            form_result = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(professional.id),
                submission_status='pending'
            )
            db.session.add(form_result)
            db.session.commit()
            
            initial_id = form_result.id
            
            # Test pending → cancelled transition
            success, cancelled_count, error = FormStatusService.cancel_forms(
                [form_result.id], professional.id
            )
            
            assert success is True
            assert cancelled_count == 1
            assert error == ""
            
            # Verify status changed
            updated_result = FormResult.query.get(initial_id)
            assert updated_result.submission_status == 'cancelled'
            
            # Test cancelled → pending transition
            success, resent_count, error = FormStatusService.resend_cancelled_forms(
                [form_result.id], professional.id
            )
            
            assert success is True
            assert resent_count == 1
            assert error == ""
            
            # Verify status changed back
            updated_result = FormResult.query.get(initial_id)
            assert updated_result.submission_status == 'pending'
            
            # Verify only one record exists throughout all transitions
            all_results = FormResult.query.filter_by(
                user_identifier=patient.email,
                form_name='form1',
                professional_id=str(professional.id)
            ).all()
            
            assert len(all_results) == 1
            assert all_results[0].id == initial_id 