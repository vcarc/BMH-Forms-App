"""
Test multiple form instances functionality for BMH Forms App
Tests that multiple instances of the same form type for a patient are properly handled
This tests the fix for the bug where second form instances were being deleted by cleanup logic
"""

import pytest
# No longer using json - back to original UserResponse approach
from datetime import datetime, timedelta

from app.models import Patient, FormResult, User
from app.extensions import db
from app.blueprints.forms.utils import save_form_result, get_user_form_results


class TestMultipleFormInstances:
    """Test that multiple instances of the same form type work correctly"""
    
    def test_multiple_form1_instances_creation(self, app_context, confirmed_user):
        """Test that multiple Form1 instances can be created for the same patient"""
        # Create a patient
        patient = Patient(
            name='Test Patient Multiple',
            email='patient.multiple@test.com',
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Create first Form1 instance
        form_result_1 = FormResult(
            form_name='form1',
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id),
            submission_status='pending',
            created_at=datetime.utcnow()
        )
        db.session.add(form_result_1)
        db.session.flush()  # Get the short_id
        
        # Complete first form - save answers to UserResponse table first (original approach)
        form_data_1 = {'1': 3, '2': 4, '3': 2, '4': 5, '5': 3}
        result_data_1 = {'total_score': 17, 'stage': 'preparation'}
        
        # Save answers to UserResponse table (this is the original way)
        from app.models import UserResponse
        for question_id, answer in form_data_1.items():
            response = UserResponse(
                user_identifier=patient.email,
                form_name='form1',
                question_id=int(question_id),
                answer=str(answer),
                professional_id=str(confirmed_user.id)
            )
            db.session.add(response)
        db.session.commit()
        
        success_1, result_id_1, error_1 = save_form_result(
            short_id=form_result_1.short_id,
            form_data=form_data_1,
            result_data=result_data_1
        )
        
        assert success_1 is True
        assert error_1 is None
        
        # Wait a moment to ensure different timestamps
        import time
        time.sleep(0.1)
        
        # Create second Form1 instance (sent later)
        form_result_2 = FormResult(
            form_name='form1',
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id),
            submission_status='pending',
            created_at=datetime.utcnow() + timedelta(minutes=1)
        )
        db.session.add(form_result_2)
        db.session.flush()  # Get the short_id
        
        # Complete second form with different answers
        form_data_2 = {'1': 2, '2': 5, '3': 4, '4': 3, '5': 4}
        result_data_2 = {'total_score': 18, 'stage': 'action'}
        
        # Save answers to UserResponse table for second form
        for question_id, answer in form_data_2.items():
            response = UserResponse(
                user_identifier=patient.email,
                form_name='form1',
                question_id=int(question_id),
                answer=str(answer),
                professional_id=str(confirmed_user.id)
            )
            db.session.add(response)
        db.session.commit()
        
        success_2, result_id_2, error_2 = save_form_result(
            short_id=form_result_2.short_id,
            form_data=form_data_2,
            result_data=result_data_2
        )
        
        assert success_2 is True
        assert error_2 is None
        
        # Verify both forms exist in database
        all_form1_results = FormResult.query.filter_by(
            form_name='form1',
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id)
        ).all()
        
        assert len(all_form1_results) == 2
        
        # Verify they have different short_ids
        short_ids = [result.short_id for result in all_form1_results]
        assert len(set(short_ids)) == 2  # All short_ids should be unique
        
        # Verify both are completed
        for result in all_form1_results:
            assert result.submission_status == 'completed'
            # Form data is now stored in UserResponse table, not FormResult
            form_answers = result.get_form_answers()
            assert len(form_answers) > 0  # Should have answers from UserResponse table
            assert result.result_data is not None  # Simple text result summary
    
    def test_dashboard_shows_both_form_instances(self, app_context, confirmed_user):
        """Test that dashboard displays both form instances, not just one"""
        # Create a patient
        patient = Patient(
            name='Test Patient Dashboard',
            email='patient.dashboard@test.com',
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Create and complete two Form1 instances
        instances_data = []
        for i in range(2):
            form_result = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(confirmed_user.id),
                submission_status='pending',
                created_at=datetime.utcnow() + timedelta(minutes=i*5)
            )
            db.session.add(form_result)
            db.session.flush()
            
            # Complete the form - save answers to UserResponse table first
            form_data = {'1': i+2, '2': i+3, '3': i+1, '4': i+4, '5': i+2}
            result_data = {'total_score': 10+i, 'stage': f'stage_{i}'}
            
            # Save answers to UserResponse table
            from app.models import UserResponse
            for question_id, answer in form_data.items():
                response = UserResponse(
                    user_identifier=patient.email,
                    form_name='form1',
                    question_id=int(question_id),
                    answer=str(answer),
                    professional_id=str(confirmed_user.id)
                )
                db.session.add(response)
            db.session.commit()
            
            success, result_id, error = save_form_result(
                short_id=form_result.short_id,
                form_data=form_data,
                result_data=result_data
            )
            
            assert success is True
            instances_data.append({
                'short_id': form_result.short_id,
                'form_data': form_data,
                'result_data': result_data
            })
        
        # Get form results as a professional (simulating dashboard query)
        success, results, error = get_user_form_results(
            user_identifier=confirmed_user.id,
            form_name='form1',
            is_professional=True
        )
        
        assert success is True
        assert error is None
        assert len(results) == 2
        
        # Verify both results are returned with correct data
        returned_short_ids = [result['short_id'] for result in results]
        expected_short_ids = [data['short_id'] for data in instances_data]
        
        assert set(returned_short_ids) == set(expected_short_ids)
        
        # Verify form data is intact for both
        for result in results:
            assert result['submission_status'] == 'completed'
            # Form data now comes from UserResponse table
            assert result['form_data'] is not None  # Should be populated by get_form_answers()
            assert len(result['form_data']) > 0  # Should have some answers
            assert result['result_data'] is not None
    
    def test_multiple_different_forms_same_patient(self, app_context, confirmed_user):
        """Test that multiple different form types for same patient work correctly"""
        # Create a patient
        patient = Patient(
            name='Test Patient Multiple Forms',
            email='patient.multiforms@test.com',
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Create Form1, Form2, and another Form1
        form_types = ['form1', 'form2', 'form1']
        created_forms = []
        
        for i, form_type in enumerate(form_types):
            form_result = FormResult(
                form_name=form_type,
                user_identifier=patient.email,
                professional_id=str(confirmed_user.id),
                submission_status='pending',
                created_at=datetime.utcnow() + timedelta(minutes=i*10)
            )
            db.session.add(form_result)
            db.session.flush()
            
            # Complete the form
            form_data = {str(j): j+i for j in range(1, 6)}
            result_data = {'total_score': 10+i, 'form_type': form_type}
            
            success, result_id, error = save_form_result(
                short_id=form_result.short_id,
                form_data=form_data,
                result_data=result_data
            )
            
            assert success is True
            created_forms.append({
                'form_name': form_type,
                'short_id': form_result.short_id
            })
        
        # Verify we have 2 Form1 instances and 1 Form2 instance
        form1_results = FormResult.query.filter_by(
            form_name='form1',
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id),
            submission_status='completed'
        ).all()
        
        form2_results = FormResult.query.filter_by(
            form_name='form2',
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id),
            submission_status='completed'
        ).all()
        
        assert len(form1_results) == 2
        assert len(form2_results) == 1
        
        # Get all results for this professional
        success, all_results, error = get_user_form_results(
            user_identifier=confirmed_user.id,
            is_professional=True
        )
        
        assert success is True
        
        # Filter to this patient's results
        patient_results = [r for r in all_results if r['user_identifier'] == patient.email]
        assert len(patient_results) == 3
        
        # Verify form type distribution
        form_names = [r['form_name'] for r in patient_results]
        assert form_names.count('form1') == 2
        assert form_names.count('form2') == 1
    
    def test_cleanup_function_preserves_multiple_instances(self, app_context, confirmed_user):
        """Test that the modified cleanup function doesn't delete legitimate multiple instances"""
        from app.blueprints.forms.utils import cleanup_duplicate_form_results
        
        # Create a patient
        patient = Patient(
            name='Test Patient Cleanup',
            email='patient.cleanup@test.com',
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Create multiple Form1 instances with different short_ids
        original_count = 3
        created_short_ids = []
        
        for i in range(original_count):
            form_result = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(confirmed_user.id),
                submission_status='completed',
                created_at=datetime.utcnow() + timedelta(minutes=i*5)
            )
            # Set simple result data (no JSON)
            form_result.result_data = f"Score: {i*10}"
            
            db.session.add(form_result)
            db.session.flush()
            created_short_ids.append(form_result.short_id)
        
        db.session.commit()
        
        # Verify all short_ids are unique
        assert len(set(created_short_ids)) == original_count
        
        # Run cleanup function
        success, cleaned_count, error = cleanup_duplicate_form_results()
        
        assert success is True
        assert error is None
        # Should not clean anything since all short_ids are unique
        assert cleaned_count == 0
        
        # Verify all forms still exist
        remaining_forms = FormResult.query.filter_by(
            form_name='form1',
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id)
        ).all()
        
        assert len(remaining_forms) == original_count
        
        # Verify all short_ids are still present
        remaining_short_ids = [form.short_id for form in remaining_forms]
        assert set(remaining_short_ids) == set(created_short_ids)
    
    def test_cleanup_function_with_unique_constraint(self, app_context, confirmed_user):
        """Test that cleanup function works correctly when UNIQUE constraint prevents duplicates"""
        from app.blueprints.forms.utils import cleanup_duplicate_form_results
        
        # Create a patient
        patient = Patient(
            name='Test Patient True Cleanup',
            email='patient.truecleanup@test.com',
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Create a form result
        form_result = FormResult(
            form_name='form1',
            user_identifier=patient.email,
            professional_id=str(confirmed_user.id),
            submission_status='completed'
        )
        db.session.add(form_result)
        db.session.flush()
        
        original_short_id = form_result.short_id
        
        # Test that the cleanup function handles the theoretical case of duplicate short_ids
        # Since the database constraint prevents creating actual duplicates, we'll test
        # that the function returns successfully with 0 cleaned records
        
        # Run cleanup function - should not find any duplicates
        success, cleaned_count, error = cleanup_duplicate_form_results()
        
        assert success is True
        assert error is None
        # Should not clean anything since short_ids are unique due to DB constraint
        assert cleaned_count == 0
        
        # Verify the original record still exists
        remaining = FormResult.query.filter_by(short_id=original_short_id).all()
        assert len(remaining) == 1
        assert remaining[0].id == form_result.id 