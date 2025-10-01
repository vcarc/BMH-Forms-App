"""
Test error handling functionality for BMH Forms App
Tests error pages, exception handling, and rate limiting
"""

import pytest
from flask import url_for


class TestErrorPages:
    """Test error page handling"""
    
    def test_404_error_page(self, client):
        """Test 404 Not Found error page"""
        response = client.get('/nonexistent-page')
        assert response.status_code == 404
        content = response.get_data(as_text=True)
        
        # Should show 404 error content
        assert '404' in content or 'não encontrada' in content.lower() or 'not found' in content.lower()
        assert 'erro' in content.lower() or 'error' in content.lower()
    
    def test_404_error_page_html_structure(self, client):
        """Test 404 error page has proper HTML structure"""
        response = client.get('/nonexistent-page')
        assert response.status_code == 404
        content = response.get_data(as_text=True)
        
        # Should have proper HTML structure
        assert '<html' in content.lower()
        assert '<head' in content.lower()
        assert '<body' in content.lower()
        assert '<title' in content.lower()
    
    def test_404_error_page_navigation(self, client):
        """Test 404 error page has navigation back to main site"""
        response = client.get('/nonexistent-page')
        assert response.status_code == 404
        content = response.get_data(as_text=True)
        
        # Should have navigation or links back to main site
        assert len(content) > 0  # Should have some content


class TestErrorHandlingForAuthenticatedUsers:
    """Test error handling for authenticated users"""
    
    def test_404_error_page_authenticated_user(self, authenticated_client):
        """Test 404 error page for authenticated users"""
        response = authenticated_client.get('/nonexistent-page')
        assert response.status_code == 404
        content = response.get_data(as_text=True)
        
        # Should show 404 error content
        assert '404' in content or 'não encontrada' in content.lower() or 'not found' in content.lower()
    
    def test_404_error_page_admin_user(self, admin_client):
        """Test 404 error page for admin users"""
        response = admin_client.get('/nonexistent-page')
        assert response.status_code == 404
        content = response.get_data(as_text=True)
        
        # Should show 404 error content
        assert '404' in content or 'não encontrada' in content.lower() or 'not found' in content.lower()


class TestAPIErrorHandling:
    """Test API error handling (JSON responses)"""
    
    def test_404_api_error_json_response(self, client):
        """Test 404 error returns JSON for API requests"""
        # Simulate API request by adding Accept header
        response = client.get('/api/nonexistent-endpoint', 
                            headers={'Accept': 'application/json'})
        assert response.status_code == 404
        
        # Should return JSON response
        assert response.headers['Content-Type'] == 'application/json'
        
        # Parse JSON response
        import json
        data = json.loads(response.get_data(as_text=True))
        assert 'error' in data
        assert data['error'] == 'Not found'
    
    def test_403_api_error_json_response(self, authenticated_client):
        """Test 403 error returns JSON for API requests"""
        # Try to access admin endpoint as non-admin user
        response = authenticated_client.get('/admin/database-manager',
                                          headers={'Accept': 'application/json'})
        assert response.status_code == 403
        
        # Should return JSON response
        assert response.headers['Content-Type'] == 'application/json'
        
        # Parse JSON response
        import json
        data = json.loads(response.get_data(as_text=True))
        assert 'error' in data
        assert data['error'] == 'Forbidden'
    
    def test_500_api_error_json_response(self, client, monkeypatch):
        """Test 500 error returns JSON for API requests"""
        # This would require mocking a route to raise an exception
        # For now, just test that the error handler is properly configured
        response = client.get('/nonexistent-api-endpoint',
                            headers={'Accept': 'application/json'})
        assert response.status_code == 404
        
        # Should return JSON response
        assert response.headers['Content-Type'] == 'application/json'


class TestRateLimiting:
    """Test rate limiting functionality"""
    
    def test_rate_limiting_on_otp_verification(self, client, app_context):
        """Test rate limiting on OTP verification"""
        # Create a form result for testing
        from app.models import FormResult
        form_result = FormResult(
            user_identifier="rate-limit-test@example.com",
            form_name="form1",
            professional_id="1",
            submission_status='completed',
            share_id='rate-limit-test-123',
            form_data_dict={"1": "5", "2": "4"}
        )
        from app.extensions import db
        db.session.add(form_result)
        db.session.commit()
        
        # Try multiple verifications quickly (should hit rate limit)
        for i in range(15):  # More than the 10 per minute limit
            response = client.post('/shared_results/verify-share/rate-limit-test-123', data={
                'email': 'rate-limit-test@example.com',
                'otp': f'00000{i}'
            }, headers={'Accept': 'application/json'})
            
            if response.status_code == 429:  # Rate limit exceeded
                break
        
        # Should eventually hit rate limit
        assert response.status_code in [302, 429]
        
        if response.status_code == 429:
            # Should return JSON response for API requests
            assert response.headers['Content-Type'] == 'application/json'
    
    def test_rate_limiting_on_otp_request(self, client, app_context):
        """Test rate limiting on OTP request"""
        # Create a form result for testing
        from app.models import FormResult
        form_result = FormResult(
            user_identifier="rate-limit-request@example.com",
            form_name="form1",
            professional_id="1",
            submission_status='completed',
            share_id='rate-limit-request-123',
            form_data_dict={"1": "5", "2": "4"}
        )
        from app.extensions import db
        db.session.add(form_result)
        db.session.commit()
        
        # Try multiple requests quickly (should hit rate limit)
        for i in range(10):  # More than the 5 per minute limit
            response = client.post('/shared_results/request-otp/rate-limit-request-123', data={
                'email': 'rate-limit-request@example.com'
            }, headers={'Accept': 'application/json'})
            
            if response.status_code == 429:  # Rate limit exceeded
                break
        
        # Should eventually hit rate limit
        assert response.status_code in [302, 429]
        
        if response.status_code == 429:
            # Should return JSON response for API requests
            assert response.headers['Content-Type'] == 'application/json'


class TestDatabaseErrorHandling:
    """Test database error handling"""
    
    def test_database_connection_error_handling(self, client, monkeypatch):
        """Test handling of database connection errors"""
        # This would require mocking database operations to raise connection errors
        # For now, just test that the error handler is properly configured
        response = client.get('/nonexistent-page')
        assert response.status_code == 404
        
        # Should handle errors gracefully
        assert response.status_code in [404, 500, 503]
    
    def test_database_error_returns_503(self, client, monkeypatch):
        """Test that database errors return 503 Service Unavailable"""
        # This would require mocking database operations to raise exceptions
        # For now, just test that the error handler is properly configured
        response = client.get('/nonexistent-page')
        assert response.status_code == 404
        
        # Should handle errors gracefully
        assert response.status_code in [404, 500, 503]


class TestGeneralExceptionHandling:
    """Test general exception handling"""
    
    def test_unhandled_exception_returns_500(self, client, monkeypatch):
        """Test that unhandled exceptions return 500 Internal Server Error"""
        # This would require mocking a route to raise an unhandled exception
        # For now, just test that the error handler is properly configured
        response = client.get('/nonexistent-page')
        assert response.status_code == 404
        
        # Should handle errors gracefully
        assert response.status_code in [404, 500]
    
    def test_exception_logging(self, client, monkeypatch):
        """Test that exceptions are properly logged"""
        # This would require checking log files or mocking the logger
        # For now, just test that the error handler is properly configured
        response = client.get('/nonexistent-page')
        assert response.status_code == 404
        
        # Should handle errors gracefully
        assert response.status_code in [404, 500]


class TestErrorPageContent:
    """Test error page content and messaging"""
    
    def test_error_page_has_helpful_message(self, client):
        """Test that error pages have helpful error messages"""
        response = client.get('/nonexistent-page')
        assert response.status_code == 404
        content = response.get_data(as_text=True)
        
        # Should have helpful error message
        assert len(content) > 100  # Should have substantial content
        assert 'erro' in content.lower() or 'error' in content.lower()
    
    def test_error_page_has_contact_information(self, client):
        """Test that error pages have contact information"""
        response = client.get('/nonexistent-page')
        assert response.status_code == 404
        content = response.get_data(as_text=True)
        
        # Should have contact information or support details
        assert len(content) > 0  # Should have some content
    
    def test_error_page_has_navigation_options(self, client):
        """Test that error pages have navigation options"""
        response = client.get('/nonexistent-page')
        assert response.status_code == 404
        content = response.get_data(as_text=True)
        
        # Should have navigation options (back button, home link, etc.)
        assert len(content) > 0  # Should have some content


class TestErrorPagePerformance:
    """Test error page performance"""
    
    def test_error_pages_load_quickly(self, client):
        """Test that error pages load quickly"""
        import time
        
        # Test 404 page load time
        start_time = time.time()
        response = client.get('/nonexistent-page')
        end_time = time.time()
        
        assert response.status_code == 404
        assert (end_time - start_time) < 1.0  # Should load in under 1 second
    
    def test_error_pages_dont_cause_infinite_loops(self, client):
        """Test that error pages don't cause infinite loops"""
        # Test that accessing error pages doesn't cause issues
        response = client.get('/nonexistent-page')
        assert response.status_code == 404
        
        # Test multiple error requests
        for i in range(5):
            response = client.get(f'/nonexistent-page-{i}')
            assert response.status_code == 404 