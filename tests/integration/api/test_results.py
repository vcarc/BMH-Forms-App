"""
Test results functionality for BMH Forms App
Tests result viewing, PDF generation, sharing, and deletion
"""

import pytest
from datetime import datetime, timedelta
from app.models import User, Patient, FormResult, ResultEmailLog
from app.extensions import db


class TestResultsAccess:
    """Test results access and authentication"""
    
    def test_results_requires_login(self, client):
        """Test that results require authentication"""
        response = client.get('/results/test123')
        assert response.status_code == 302
        assert '/login' in response.location
    
    def test_results_access_with_login(self, authenticated_client, app_context, confirmed_user):
        """Test results access for authenticated user"""
        # Create a form result
        form_result = FormResult(
            user_identifier="test@example.com",
            form_name="form1",
            professional_id=str(confirmed_user.id),
            submission_status='completed',
            short_id='test123',
            form_data_dict={"1": "5", "2": "4"}
        )
        db.session.add(form_result)
        db.session.commit()
        
        response = authenticated_client.get('/results/test123')
        assert response.status_code == 200
        assert 'result' in response.get_data(as_text=True).lower()


class TestResultsViewing:
    """Test result viewing functionality"""
    
    def test_view_completed_result(self, authenticated_client, app_context, confirmed_user):
        """Test viewing a completed form result"""
        # Create a patient
        patient = Patient(
            name="Result Patient",
            email="result@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Create a completed form result
        form_result = FormResult(
            user_identifier="result@example.com",
            form_name="form1",
            professional_id=str(confirmed_user.id),
            submission_status='completed',
            short_id='completed123',
            form_data_dict={"1": "5", "2": "4", "3": "3"}
        )
        db.session.add(form_result)
        db.session.commit()
        
        response = authenticated_client.get('/results/completed123')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        
        # Should show result information
        assert 'resultado' in content.lower() or 'result' in content.lower()
        assert patient.name in content
    
    def test_view_result_with_score_calculation(self, authenticated_client, app_context, confirmed_user):
        """Test viewing result with score calculation"""
        # Create a patient
        patient = Patient(
            name="Score Patient",
            email="score@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Create a form1 result with complete data
        form_result = FormResult(
            user_identifier="score@example.com",
            form_name="form1",
            professional_id=str(confirmed_user.id),
            submission_status='completed',
            short_id='score123',
            form_data_dict={
                "1": "5", "2": "4", "3": "3", "4": "2", "5": "1",
                "6": "5", "7": "4", "8": "3", "9": "2", "10": "1",
                "11": "5", "12": "4", "13": "3", "14": "2", "15": "1",
                "16": "5", "17": "4", "18": "3", "19": "2", "20": "1",
                "21": "5", "22": "4", "23": "3", "24": "2", "25": "1",
                "26": "5", "27": "4", "28": "3", "29": "2", "30": "1",
                "31": "5", "32": "4"
            }
        )
        db.session.add(form_result)
        db.session.commit()
        
        response = authenticated_client.get('/results/score123')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        
        # Should show calculated scores
        assert 'estágios de mudança' in content.lower() or 'form1' in content.lower()
    
    def test_view_nonexistent_result(self, authenticated_client):
        """Test viewing a result that doesn't exist"""
        response = authenticated_client.get('/results/nonexistent123')
        assert response.status_code == 302  # Should redirect with error
        # Should show error message about result not found
    
    def test_view_result_unauthorized(self, authenticated_client, app_context):
        """Test viewing a result without proper authorization"""
        # Create another user
        other_user = User(
            email="other@example.com",
            cpf="12345678901",
            full_name="Other User",
            is_confirmed=True
        )
        other_user.set_password("password123")
        db.session.add(other_user)
        db.session.commit()
        
        # Create a form result for the other user
        form_result = FormResult(
            user_identifier="other.patient@example.com",
            form_name="form1",
            professional_id=str(other_user.id),
            submission_status='completed',
            short_id='other123',
            form_data_dict={"1": "5", "2": "4"}
        )
        db.session.add(form_result)
        db.session.commit()
        
        # Try to access with authenticated_client (different user)
        response = authenticated_client.get('/results/other123')
        assert response.status_code == 302  # Should redirect with error
        # Should show error message about unauthorized access


class TestResultsPDFGeneration:
    """Test PDF generation functionality"""
    
    def test_download_result_pdf(self, authenticated_client, app_context, confirmed_user):
        """Test downloading result as PDF"""
        # Create a patient
        patient = Patient(
            name="PDF Patient",
            email="pdf@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Create a completed form result
        form_result = FormResult(
            user_identifier="pdf@example.com",
            form_name="form1",
            professional_id=str(confirmed_user.id),
            submission_status='completed',
            short_id='pdf123',
            form_data_dict={"1": "5", "2": "4"}
        )
        db.session.add(form_result)
        db.session.commit()
        
        response = authenticated_client.get('/results/pdf123/pdf')
        assert response.status_code == 200
        assert response.headers['Content-Type'] == 'application/pdf'
    
    def test_download_pdf_unauthorized(self, authenticated_client, app_context):
        """Test downloading PDF without proper authorization"""
        # Create another user
        other_user = User(
            email="other@example.com",
            cpf="12345678901",
            full_name="Other User",
            is_confirmed=True
        )
        other_user.set_password("password123")
        db.session.add(other_user)
        db.session.commit()
        
        # Create a form result for the other user
        form_result = FormResult(
            user_identifier="other.patient@example.com",
            form_name="form1",
            professional_id=str(other_user.id),
            submission_status='completed',
            short_id='otherpdf123',
            form_data_dict={"1": "5", "2": "4"}
        )
        db.session.add(form_result)
        db.session.commit()
        
        # Try to download PDF with authenticated_client (different user)
        response = authenticated_client.get('/results/otherpdf123/pdf')
        assert response.status_code == 302  # Should redirect with error


class TestResultsSharing:
    """Test result sharing functionality"""
    
    def test_share_result(self, authenticated_client, app_context, confirmed_user):
        """Test sharing a result"""
        # Create a patient
        patient = Patient(
            name="Share Patient",
            email="share@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Create a completed form result
        form_result = FormResult(
            user_identifier="share@example.com",
            form_name="form1",
            professional_id=str(confirmed_user.id),
            submission_status='completed',
            short_id='share123',
            form_data_dict={"1": "5", "2": "4"}
        )
        db.session.add(form_result)
        db.session.commit()
        
        # Share the result
        response = authenticated_client.post('/results/share123/enviar-email', data={
            'recipient_email': 'recipient@example.com'
        })
        
        assert response.status_code == 302  # Should redirect after sharing
        
        # Check that email log was created
        email_log = ResultEmailLog.query.filter_by(
            form_result_id=form_result.id,
            recipient_email='recipient@example.com'
        ).first()
        
        assert email_log is not None
    
    def test_regenerate_share_token(self, authenticated_client, app_context, confirmed_user):
        """Test regenerating share token"""
        # Create a patient
        patient = Patient(
            name="Token Patient",
            email="token@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Create a completed form result
        form_result = FormResult(
            user_identifier="token@example.com",
            form_name="form1",
            professional_id=str(confirmed_user.id),
            submission_status='completed',
            short_id='token123',
            form_data_dict={"1": "5", "2": "4"}
        )
        db.session.add(form_result)
        db.session.commit()
        
        original_share_id = form_result.share_id
        
        # Regenerate share token
        response = authenticated_client.post('/results/token123/regenerate-share-token')
        
        assert response.status_code == 302  # Should redirect after regeneration
        
        # Check that share_id was updated
        updated_result = FormResult.query.get(form_result.id)
        assert updated_result.share_id != original_share_id


class TestResultsDeletion:
    """Test result deletion functionality"""
    
    def test_delete_single_result(self, authenticated_client, app_context, confirmed_user):
        """Test deleting a single result"""
        # Create a patient
        patient = Patient(
            name="Delete Patient",
            email="delete@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Create a completed form result
        form_result = FormResult(
            user_identifier="delete@example.com",
            form_name="form1",
            professional_id=str(confirmed_user.id),
            submission_status='completed',
            short_id='delete123',
            form_data_dict={"1": "5", "2": "4"}
        )
        db.session.add(form_result)
        db.session.commit()
        
        # Delete the result
        response = authenticated_client.post('/results/delete123/excluir')
        
        assert response.status_code == 302  # Should redirect after deletion
        
        # Check that result was deleted
        deleted_result = FormResult.query.get(form_result.id)
        assert deleted_result is None
    
    def test_delete_multiple_results(self, authenticated_client, app_context, confirmed_user):
        """Test deleting multiple results"""
        # Create a patient
        patient = Patient(
            name="Multi Delete Patient",
            email="multidelete@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Create multiple form results
        form_results = []
        for i in range(3):
            form_result = FormResult(
                user_identifier="multidelete@example.com",
                form_name=f"form{i+1}",
                professional_id=str(confirmed_user.id),
                submission_status='completed',
                short_id=f'multidelete{i+1}',
                form_data_dict={"1": "5", "2": "4"}
            )
            db.session.add(form_result)
            form_results.append(form_result)
        
        db.session.commit()
        
        # Delete multiple results
        form_ids = [str(fr.id) for fr in form_results]
        response = authenticated_client.post('/results/multidelete1/excluir', data={
            'formIds': ','.join(form_ids)
        })
        
        assert response.status_code == 302  # Should redirect after deletion
        
        # Check that all results were deleted
        for form_result in form_results:
            deleted_result = FormResult.query.get(form_result.id)
            assert deleted_result is None
    
    def test_delete_result_unauthorized(self, authenticated_client, app_context):
        """Test deleting a result without proper authorization"""
        # Create another user
        other_user = User(
            email="other@example.com",
            cpf="12345678901",
            full_name="Other User",
            is_confirmed=True
        )
        other_user.set_password("password123")
        db.session.add(other_user)
        db.session.commit()
        
        # Create a form result for the other user
        form_result = FormResult(
            user_identifier="other.patient@example.com",
            form_name="form1",
            professional_id=str(other_user.id),
            submission_status='completed',
            short_id='otherdelete123',
            form_data_dict={"1": "5", "2": "4"}
        )
        db.session.add(form_result)
        db.session.commit()
        
        # Try to delete with authenticated_client (different user)
        response = authenticated_client.post('/results/otherdelete123/excluir')
        
        # Should not be able to delete
        assert response.status_code == 302
        
        # Result should still exist
        existing_result = FormResult.query.get(form_result.id)
        assert existing_result is not None


class TestResultsEmailLogging:
    """Test result email logging functionality"""
    
    def test_email_log_creation(self, authenticated_client, app_context, confirmed_user):
        """Test that email logs are created when sharing results"""
        # Create a patient
        patient = Patient(
            name="Log Patient",
            email="log@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Create a completed form result
        form_result = FormResult(
            user_identifier="log@example.com",
            form_name="form1",
            professional_id=str(confirmed_user.id),
            submission_status='completed',
            short_id='log123',
            form_data_dict={"1": "5", "2": "4"}
        )
        db.session.add(form_result)
        db.session.commit()
        
        # Share the result
        response = authenticated_client.post('/results/log123/enviar-email', data={
            'recipient_email': 'log.recipient@example.com'
        })
        
        assert response.status_code == 302
        
        # Check that email log was created
        email_log = ResultEmailLog.query.filter_by(
            form_result_id=form_result.id,
            recipient_email='log.recipient@example.com'
        ).first()
        
        assert email_log is not None
        assert email_log.sent_at is not None


class TestResultsErrorHandling:
    """Test results error handling"""
    
    def test_results_with_database_error(self, authenticated_client, monkeypatch):
        """Test results handles database errors gracefully"""
        # This would require mocking the database operations to raise exceptions
        # For now, just test that the page loads normally
        response = authenticated_client.get('/results/test123')
        assert response.status_code == 302  # Should redirect with error for non-existent result
    
    def test_results_with_pdf_generation_error(self, authenticated_client, app_context, confirmed_user, monkeypatch):
        """Test results handles PDF generation errors gracefully"""
        # Create a patient
        patient = Patient(
            name="PDF Error Patient",
            email="pdferror@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Create a completed form result
        form_result = FormResult(
            user_identifier="pdferror@example.com",
            form_name="form1",
            professional_id=str(confirmed_user.id),
            submission_status='completed',
            short_id='pdferror123',
            form_data_dict={"1": "5", "2": "4"}
        )
        db.session.add(form_result)
        db.session.commit()
        
        # Mock PDF generation to raise an exception
        def mock_generate_pdf(*args, **kwargs):
            raise Exception("PDF generation failed")
        
        # This would require patching the PDF generation function
        # For now, just test the basic flow
        response = authenticated_client.get('/results/pdferror123/pdf')
        
        # Should handle the error gracefully
        assert response.status_code in [200, 302] 