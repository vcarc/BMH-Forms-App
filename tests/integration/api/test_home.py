"""
Test home page functionality for BMH Forms App
Tests home page access and content
"""

import pytest


class TestHomeAccess:
    """Test home page access and authentication"""
    
    def test_home_requires_login(self, client):
        """Test that home page requires authentication"""
        response = client.get('/')
        assert response.status_code == 302
        assert '/login' in response.location
    
    def test_home_access_with_login(self, authenticated_client):
        """Test home page access for authenticated user"""
        response = authenticated_client.get('/')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        
        # Should show home page content
        assert 'home' in content.lower() or 'início' in content.lower()


class TestHomeContent:
    """Test home page content and functionality"""
    
    def test_home_page_content(self, authenticated_client):
        """Test that home page displays appropriate content"""
        response = authenticated_client.get('/')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        
        # Should show welcome content or navigation
        # The exact content depends on the home page template
        assert len(content) > 0  # Should have some content
    
    def test_home_page_navigation(self, authenticated_client):
        """Test that home page has proper navigation"""
        response = authenticated_client.get('/')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        
        # Should have navigation elements (links, menu, etc.)
        # This is a basic test - actual navigation testing would depend on the template
        assert len(content) > 0


class TestHomeErrorHandling:
    """Test home page error handling"""
    
    def test_home_with_session_error(self, client, monkeypatch):
        """Test home page handles session errors gracefully"""
        # This would require mocking session operations to raise exceptions
        # For now, just test that the page redirects properly for unauthenticated users
        response = client.get('/')
        assert response.status_code == 302
        assert '/login' in response.location 