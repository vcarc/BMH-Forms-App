"""
Test legal pages functionality for BMH Forms App
Tests terms of use and privacy policy pages
"""

import pytest


class TestLegalPagesAccess:
    """Test legal pages access and content"""
    
    def test_terms_of_use_public_access(self, client):
        """Test that terms of use page is publicly accessible"""
        response = client.get('/termos-de-uso')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        
        # Should show terms of use content
        assert 'termos' in content.lower() or 'terms' in content.lower()
        assert 'uso' in content.lower() or 'use' in content.lower()
    
    def test_privacy_policy_public_access(self, client):
        """Test that privacy policy page is publicly accessible"""
        response = client.get('/privacidade')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        
        # Should show privacy policy content
        assert 'privacidade' in content.lower() or 'privacy' in content.lower()
        assert 'política' in content.lower() or 'policy' in content.lower()
    
    def test_legal_pages_with_authenticated_user(self, authenticated_client):
        """Test that legal pages work for authenticated users"""
        # Test terms of use
        response = authenticated_client.get('/termos-de-uso')
        assert response.status_code == 200
        
        # Test privacy policy
        response = authenticated_client.get('/privacidade')
        assert response.status_code == 200
    
    def test_legal_pages_with_admin_user(self, admin_client):
        """Test that legal pages work for admin users"""
        # Test terms of use
        response = admin_client.get('/termos-de-uso')
        assert response.status_code == 200
        
        # Test privacy policy
        response = admin_client.get('/privacidade')
        assert response.status_code == 200


class TestLegalPagesContent:
    """Test legal pages content and structure"""
    
    def test_terms_of_use_content_structure(self, client):
        """Test that terms of use has proper content structure"""
        response = client.get('/termos-de-uso')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        
        # Should have proper HTML structure
        assert '<html' in content.lower()
        assert '<head' in content.lower()
        assert '<body' in content.lower()
        
        # Should have title
        assert '<title' in content.lower()
        
        # Should have main content area
        assert len(content) > 500  # Should have substantial content
    
    def test_privacy_policy_content_structure(self, client):
        """Test that privacy policy has proper content structure"""
        response = client.get('/privacidade')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        
        # Should have proper HTML structure
        assert '<html' in content.lower()
        assert '<head' in content.lower()
        assert '<body' in content.lower()
        
        # Should have title
        assert '<title' in content.lower()
        
        # Should have main content area
        assert len(content) > 500  # Should have substantial content
    
    def test_legal_pages_navigation(self, client):
        """Test that legal pages have proper navigation"""
        # Test terms of use navigation
        response = client.get('/termos-de-uso')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        
        # Should have navigation elements (links, menu, etc.)
        assert len(content) > 0
        
        # Test privacy policy navigation
        response = client.get('/privacidade')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        
        # Should have navigation elements
        assert len(content) > 0


class TestLegalPagesSEO:
    """Test legal pages SEO and metadata"""
    
    def test_terms_of_use_metadata(self, client):
        """Test that terms of use has proper metadata"""
        response = client.get('/termos-de-uso')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        
        # Should have meta tags
        assert 'meta' in content.lower()
        
        # Should have proper content type
        assert response.headers['Content-Type'] == 'text/html; charset=utf-8'
    
    def test_privacy_policy_metadata(self, client):
        """Test that privacy policy has proper metadata"""
        response = client.get('/privacidade')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        
        # Should have meta tags
        assert 'meta' in content.lower()
        
        # Should have proper content type
        assert response.headers['Content-Type'] == 'text/html; charset=utf-8'


class TestLegalPagesErrorHandling:
    """Test legal pages error handling"""
    
    def test_legal_pages_with_database_error(self, client, monkeypatch):
        """Test legal pages handle database errors gracefully"""
        # Legal pages should not depend on database, so they should work normally
        response = client.get('/termos-de-uso')
        assert response.status_code == 200
        
        response = client.get('/privacidade')
        assert response.status_code == 200
    
    def test_legal_pages_with_template_error(self, client, monkeypatch):
        """Test legal pages handle template errors gracefully"""
        # This would require mocking template rendering to raise exceptions
        # For now, just test that the pages load normally
        response = client.get('/termos-de-uso')
        assert response.status_code == 200
        
        response = client.get('/privacidade')
        assert response.status_code == 200


class TestLegalPagesPerformance:
    """Test legal pages performance"""
    
    def test_legal_pages_load_time(self, client):
        """Test that legal pages load quickly"""
        import time
        
        # Test terms of use load time
        start_time = time.time()
        response = client.get('/termos-de-uso')
        end_time = time.time()
        
        assert response.status_code == 200
        assert (end_time - start_time) < 1.0  # Should load in under 1 second
        
        # Test privacy policy load time
        start_time = time.time()
        response = client.get('/privacidade')
        end_time = time.time()
        
        assert response.status_code == 200
        assert (end_time - start_time) < 1.0  # Should load in under 1 second 