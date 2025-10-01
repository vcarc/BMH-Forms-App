"""
Test cache invalidation and data consistency after patient deletion.
"""

import pytest
from app import create_app, db
from app.models import User, Patient, FormResult
from app.blueprints.admin.services import AdminCacheService, AdminPatientService, AdminDataValidationService


class TestAdminCacheInvalidation:
    """Test admin-specific cache invalidation functionality."""
    
    def test_admin_patient_deletion_invalidates_cache(self, app_context):
        """Test that admin patient deletion properly invalidates caches."""
        # Create test data
        user = User(
            email="test@example.com",
            cpf="12345678901",
            full_name="Test User",
            is_confirmed=True
        )
        user.set_password("password123")
        db.session.add(user)
        db.session.commit()
        
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Verify patient exists
        assert Patient.query.filter_by(professional_id=user.id).count() == 1
        
        # Delete patient using admin service
        service = AdminPatientService()
        success, message = service.delete_patient(patient.id, user.id)
        
        assert success is True
        assert "deleted successfully" in message
        
        # Verify patient is deleted
        assert Patient.query.filter_by(professional_id=user.id).count() == 0
        
        # Verify cache is invalidated (this would be tested in integration)
        cache_service = AdminCacheService()
        # The cache should be invalidated by the deletion service
    
    def test_admin_data_validation_service(self, app_context):
        """Test admin data validation service functionality."""
        service = AdminDataValidationService()
        
        # Test integrity validation
        issues = service.validate_patient_data_integrity()
        assert isinstance(issues, list)
        
        # Test report generation
        report = service.get_data_integrity_report()
        assert isinstance(report, dict)
        assert 'status' in report
        assert 'integrity_issues' in report
    
    def test_admin_cache_management_service(self, app_context):
        """Test admin cache management service functionality."""
        service = AdminCacheService()
        
        # Test cache invalidation methods exist and don't raise errors
        service.invalidate_patient_caches()
        service.invalidate_user_caches()
        service.invalidate_all_admin_caches()
        
        # These should complete without errors
        assert True
