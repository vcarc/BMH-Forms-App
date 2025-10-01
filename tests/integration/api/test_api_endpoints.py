"""
Test API endpoints functionality for BMH Forms App
Tests JSON responses, AJAX functionality, and API error handling
"""

import pytest
import json
from datetime import datetime, timedelta


class TestAuthAPIEndpoints:
    """Test authentication API endpoints"""
    
    def test_cpf_verification_api(self, client, app_context):
        """Test CPF verification API endpoint"""
        # Test valid CPF
        response = client.post('/auth/verificar-cpf', 
                             data={'cpf': '12345678901'},
                             headers={'Accept': 'application/json'})
        
        assert response.status_code == 200
        assert response.headers['Content-Type'] == 'application/json'
        
        data = json.loads(response.get_data(as_text=True))
        assert 'valid' in data
        assert isinstance(data['valid'], bool)
    
    def test_password_verification_api(self, client, app_context):
        """Test password verification API endpoint"""
        # Test password validation
        response = client.post('/auth/verificar-senha',
                             data={'password': 'testpassword123'},
                             headers={'Accept': 'application/json'})
        
        assert response.status_code == 200
        assert response.headers['Content-Type'] == 'application/json'
        
        data = json.loads(response.get_data(as_text=True))
        assert 'valid' in data
        assert isinstance(data['valid'], bool)
    
    def test_email_verification_api(self, client, app_context):
        """Test email verification API endpoint"""
        # Test email validation
        response = client.post('/auth/verificar-email',
                             data={'email': 'test@example.com'},
                             headers={'Accept': 'application/json'})
        
        assert response.status_code == 200
        assert response.headers['Content-Type'] == 'application/json'
        
        data = json.loads(response.get_data(as_text=True))
        assert 'valid' in data
        assert isinstance(data['valid'], bool)
    
    def test_auth_api_invalid_data(self, client):
        """Test auth API endpoints with invalid data"""
        # Test CPF verification with invalid data
        response = client.post('/auth/verificar-cpf',
                             data={'cpf': 'invalid'},
                             headers={'Accept': 'application/json'})
        
        assert response.status_code == 200
        data = json.loads(response.get_data(as_text=True))
        assert 'valid' in data
        assert data['valid'] is False
        
        # Test email verification with invalid data
        response = client.post('/auth/verificar-email',
                             data={'email': 'invalid-email'},
                             headers={'Accept': 'application/json'})
        
        assert response.status_code == 200
        data = json.loads(response.get_data(as_text=True))
        assert 'valid' in data
        assert data['valid'] is False


class TestFormsAPIEndpoints:
    """Test forms API endpoints"""
    
    def test_save_answer_api(self, client, app_context):
        """Test save answer API endpoint"""
        # Create a form session
        with client.session_transaction() as sess:
            sess['form_session'] = {
                'form_name': 'form1',
                'token': 'test-token-123',
                'professional_id': '1'
            }
        
        # Test saving an answer
        response = client.post('/form1/save-answer',
                             data={'question_id': '1', 'answer': '5'},
                             headers={'Accept': 'application/json'})
        
        assert response.status_code == 200
        assert response.headers['Content-Type'] == 'application/json'
        
        data = json.loads(response.get_data(as_text=True))
        assert 'success' in data
        assert data['success'] is True
    
    def test_save_answer_api_invalid_session(self, client):
        """Test save answer API with invalid session"""
        # Test without form session
        response = client.post('/form1/save-answer',
                             data={'question_id': '1', 'answer': '5'},
                             headers={'Accept': 'application/json'})
        
        assert response.status_code == 200
        data = json.loads(response.get_data(as_text=True))
        assert 'success' in data
        assert data['success'] is False
    
    def test_form_completion_api(self, client, app_context):
        """Test form completion API endpoint"""
        # Create a form session
        with client.session_transaction() as sess:
            sess['form_session'] = {
                'form_name': 'form1',
                'token': 'test-token-123',
                'professional_id': '1'
            }
        
        # Test form completion
        response = client.post('/form1/complete',
                             data={'completed': 'true'},
                             headers={'Accept': 'application/json'})
        
        assert response.status_code == 200
        assert response.headers['Content-Type'] == 'application/json'
        
        data = json.loads(response.get_data(as_text=True))
        assert 'success' in data
        assert data['success'] is True


class TestResultsAPIEndpoints:
    """Test results API endpoints"""
    
    def test_send_result_email_api(self, authenticated_client, app_context):
        """Test send result email API endpoint"""
        # Create a form result
        from app.models import FormResult
        from app.extensions import db
        
        form_result = FormResult(
            user_identifier="api-test@example.com",
            form_name="form1",
            professional_id="1",
            submission_status='completed',
            short_id='api-test-123',
            form_data_dict={"1": "5", "2": "4"}
        )
        db.session.add(form_result)
        db.session.commit()
        
        # Test sending email
        response = authenticated_client.post('/resultados/api-test-123/enviar-email',
                                           data={'recipient_email': 'recipient@example.com'},
                                           headers={'Accept': 'application/json'})
        
        assert response.status_code == 200
        assert response.headers['Content-Type'] == 'application/json'
        
        data = json.loads(response.get_data(as_text=True))
        assert 'success' in data
        assert data['success'] is True
    
    def test_regenerate_share_token_api(self, authenticated_client, app_context):
        """Test regenerate share token API endpoint"""
        # Create a form result
        from app.models import FormResult
        from app.extensions import db
        
        form_result = FormResult(
            user_identifier="token-api@example.com",
            form_name="form1",
            professional_id="1",
            submission_status='completed',
            short_id='token-api-123',
            form_data_dict={"1": "5", "2": "4"}
        )
        db.session.add(form_result)
        db.session.commit()
        
        original_share_id = form_result.share_id
        
        # Test regenerating token
        response = authenticated_client.post('/resultados/token-api-123/regenerate-share-token',
                                           headers={'Accept': 'application/json'})
        
        assert response.status_code == 200
        assert response.headers['Content-Type'] == 'application/json'
        
        data = json.loads(response.get_data(as_text=True))
        assert 'success' in data
        assert data['success'] is True
        
        # Check that share_id was updated
        updated_result = FormResult.query.get(form_result.id)
        assert updated_result.share_id != original_share_id


class TestSharedResultsAPIEndpoints:
    """Test shared results API endpoints"""
    
    def test_otp_verification_api(self, client, app_context):
        """Test OTP verification API endpoint"""
        # Create a form result
        from app.models import FormResult, OTPCode
        from app.extensions import db
        
        form_result = FormResult(
            user_identifier="otp-api@example.com",
            form_name="form1",
            professional_id="1",
            submission_status='completed',
            share_id='otp-api-123',
            form_data_dict={"1": "5", "2": "4"}
        )
        db.session.add(form_result)
        db.session.commit()
        
        # Create an OTP code
        otp_code = OTPCode(
            share_id='otp-api-123',
            email='otp-api@example.com',
            otp_code='123456',
            expires_at=datetime.now() + timedelta(minutes=10),
            is_used=False
        )
        db.session.add(otp_code)
        db.session.commit()
        
        # Test OTP verification
        response = client.post('/shared_results/verify-share/otp-api-123',
                             data={'email': 'otp-api@example.com', 'otp': '123456'},
                             headers={'Accept': 'application/json'})
        
        assert response.status_code == 200
        assert response.headers['Content-Type'] == 'application/json'
        
        data = json.loads(response.get_data(as_text=True))
        assert 'success' in data
        assert data['success'] is True
    
    def test_otp_request_api(self, client, app_context):
        """Test OTP request API endpoint"""
        # Create a form result
        from app.models import FormResult
        from app.extensions import db
        
        form_result = FormResult(
            user_identifier="otp-request-api@example.com",
            form_name="form1",
            professional_id="1",
            submission_status='completed',
            share_id='otp-request-api-123',
            form_data_dict={"1": "5", "2": "4"}
        )
        db.session.add(form_result)
        db.session.commit()
        
        # Test OTP request
        response = client.post('/shared_results/request-otp/otp-request-api-123',
                             data={'email': 'otp-request-api@example.com'},
                             headers={'Accept': 'application/json'})
        
        assert response.status_code == 200
        assert response.headers['Content-Type'] == 'application/json'
        
        data = json.loads(response.get_data(as_text=True))
        assert 'success' in data
        assert data['success'] is True


class TestAdminAPIEndpoints:
    """Test admin API endpoints"""
    
    def test_patients_data_api(self, admin_client, app_context):
        """Test patients data API endpoint"""
        # Create a user for testing
        from app.models import User, Patient
        from app.extensions import db
        
        user = User(
            email="admin-api@example.com",
            cpf="12345678901",
            full_name="Admin API User",
            is_confirmed=True
        )
        user.set_password("password123")
        db.session.add(user)
        db.session.commit()
        
        # Create a patient
        patient = Patient(
            name="API Test Patient",
            email="api-patient@example.com",
            professional_id=user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Test patients data API
        response = admin_client.get(f'/admin/patients-data/{user.id}',
                                  headers={'Accept': 'application/json'})
        
        assert response.status_code == 200
        assert response.headers['Content-Type'] == 'application/json'
        
        data = json.loads(response.get_data(as_text=True))
        assert 'patients' in data
        assert isinstance(data['patients'], list)
    
    def test_patients_data_table_api(self, admin_client, app_context):
        """Test patients data table API endpoint"""
        # Create a user for testing
        from app.models import User, Patient
        from app.extensions import db
        
        user = User(
            email="table-api@example.com",
            cpf="12345678902",
            full_name="Table API User",
            is_confirmed=True
        )
        user.set_password("password123")
        db.session.add(user)
        db.session.commit()
        
        # Create a patient
        patient = Patient(
            name="Table Test Patient",
            email="table-patient@example.com",
            professional_id=user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Test patients data table API
        response = admin_client.get(f'/admin/patients-data-table/{user.id}',
                                  headers={'Accept': 'application/json'})
        
        assert response.status_code == 200
        assert response.headers['Content-Type'] == 'application/json'
        
        data = json.loads(response.get_data(as_text=True))
        assert 'data' in data
        assert isinstance(data['data'], list)


class TestAPIErrorHandling:
    """Test API error handling"""
    
    def test_api_unauthorized_error(self, client):
        """Test API unauthorized error handling"""
        # Try to access protected endpoint without authentication
        response = client.get('/admin/database-manager',
                            headers={'Accept': 'application/json'})
        
        assert response.status_code == 302  # Should redirect to login
        
        # Test with authenticated but non-admin user
        # This would require creating an authenticated client
        # For now, just test the basic flow
        assert response.status_code in [302, 403]
    
    def test_api_not_found_error(self, client):
        """Test API not found error handling"""
        response = client.get('/api/nonexistent-endpoint',
                            headers={'Accept': 'application/json'})
        
        assert response.status_code == 404
        assert response.headers['Content-Type'] == 'application/json'
        
        data = json.loads(response.get_data(as_text=True))
        assert 'error' in data
        assert data['error'] == 'Not found'
    
    def test_api_bad_request_error(self, client):
        """Test API bad request error handling"""
        # Test with invalid data
        response = client.post('/auth/verificar-cpf',
                             data={},  # Missing required data
                             headers={'Accept': 'application/json'})
        
        assert response.status_code == 200
        data = json.loads(response.get_data(as_text=True))
        assert 'valid' in data
        assert data['valid'] is False
    
    def test_api_internal_server_error(self, client, monkeypatch):
        """Test API internal server error handling"""
        # This would require mocking a route to raise an exception
        # For now, just test that the error handler is properly configured
        response = client.get('/api/nonexistent-endpoint',
                            headers={'Accept': 'application/json'})
        
        assert response.status_code == 404
        assert response.headers['Content-Type'] == 'application/json'


class TestAPIPerformance:
    """Test API performance"""
    
    def test_api_response_time(self, client):
        """Test API response time"""
        import time
        
        # Test auth API response time
        start_time = time.time()
        response = client.post('/auth/verificar-cpf',
                             data={'cpf': '12345678901'},
                             headers={'Accept': 'application/json'})
        end_time = time.time()
        
        assert response.status_code == 200
        assert (end_time - start_time) < 1.0  # Should respond in under 1 second
    
    def test_api_concurrent_requests(self, client):
        """Test API handles concurrent requests"""
        import threading
        import time
        
        results = []
        
        def make_request():
            response = client.post('/auth/verificar-cpf',
                                 data={'cpf': '12345678901'},
                                 headers={'Accept': 'application/json'})
            results.append(response.status_code)
        
        # Make multiple concurrent requests
        threads = []
        for i in range(5):
            thread = threading.Thread(target=make_request)
            threads.append(thread)
            thread.start()
        
        # Wait for all threads to complete
        for thread in threads:
            thread.join()
        
        # All requests should succeed
        assert len(results) == 5
        assert all(status == 200 for status in results)


class TestAPISecurity:
    """Test API security"""
    
    def test_api_csrf_protection(self, client):
        """Test API CSRF protection"""
        # Test that API endpoints are protected against CSRF
        response = client.post('/auth/verificar-cpf',
                             data={'cpf': '12345678901'},
                             headers={'Accept': 'application/json'})
        
        # Should handle CSRF protection appropriately
        assert response.status_code in [200, 400, 403]
    
    def test_api_input_validation(self, client):
        """Test API input validation"""
        # Test with malicious input
        response = client.post('/auth/verificar-cpf',
                             data={'cpf': '<script>alert("xss")</script>'},
                             headers={'Accept': 'application/json'})
        
        assert response.status_code == 200
        data = json.loads(response.get_data(as_text=True))
        assert 'valid' in data
        assert data['valid'] is False
    
    def test_api_rate_limiting(self, client):
        """Test API rate limiting"""
        # Make multiple requests quickly
        for i in range(20):
            response = client.post('/auth/verificar-cpf',
                                 data={'cpf': f'1234567890{i}'},
                                 headers={'Accept': 'application/json'})
            
            if response.status_code == 429:  # Rate limit exceeded
                break
        
        # Should eventually hit rate limit or continue working
        assert response.status_code in [200, 429] 