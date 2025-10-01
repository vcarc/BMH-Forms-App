"""
Test admin functionality for BMH Forms App
Tests database management, CSV import, member management, and settings
"""

import pytest
import io
from datetime import datetime, timedelta
from app.models import User, CVSMember, Patient, FormResult
from app.extensions import db


class TestAdminAccess:
    """Test admin access and authentication"""
    
    def test_admin_requires_login(self, client):
        """Test that admin requires authentication"""
        response = client.get('/admin/database-manager')
        assert response.status_code == 302
        assert '/login' in response.location
    
    def test_admin_requires_admin_role(self, authenticated_client):
        """Test that admin requires admin role"""
        response = authenticated_client.get('/admin/database-manager')
        assert response.status_code == 403  # Should be forbidden for non-admin users
    
    def test_admin_access_with_admin_role(self, admin_client):
        """Test admin access for admin user"""
        response = admin_client.get('/admin/database-manager')
        assert response.status_code == 200
        assert 'admin' in response.get_data(as_text=True).lower() or 'database' in response.get_data(as_text=True).lower()


class TestAdminDatabaseManager:
    """Test database manager functionality"""
    
    def test_database_manager_shows_members(self, admin_client, app_context):
        """Test that database manager displays CVS members"""
        # Create a CVS member
        cvs_member = CVSMember(
            id_dav="12345",
            cpf="12345678901",
            full_name="Test CVS Member"
        )
        db.session.add(cvs_member)
        db.session.commit()
        
        response = admin_client.get('/admin/database-manager')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        
        # Should show CVS member information
        assert 'Test CVS Member' in content
        assert '12345678901' in content
    
    def test_database_manager_shows_users(self, admin_client, app_context, confirmed_user):
        """Test that database manager displays users"""
        response = admin_client.get('/admin/database-manager')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        
        # Should show user information
        assert confirmed_user.full_name in content
        assert confirmed_user.email in content
    
    def test_database_manager_search_functionality(self, admin_client, app_context):
        """Test database manager search functionality"""
        # Create test data
        cvs_member = CVSMember(
            id_dav="12345",
            cpf="12345678901",
            full_name="Search Test Member"
        )
        db.session.add(cvs_member)
        db.session.commit()
        
        # Search by name
        response = admin_client.get('/admin/database-manager?search=Search Test')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        assert 'Search Test Member' in content
        
        # Search by CPF
        response = admin_client.get('/admin/database-manager?search=12345678901')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        assert 'Search Test Member' in content


class TestAdminCSVImport:
    """Test CSV import functionality"""
    
    def test_csv_upload_template_download(self, admin_client):
        """Test downloading CSV template"""
        response = admin_client.get('/admin/baixar-modelo')
        assert response.status_code == 200
        assert response.headers['Content-Type'] == 'text/csv'
    
    def test_csv_upload_with_valid_data(self, admin_client, app_context):
        """Test uploading valid CSV data"""
        # Create CSV content
        csv_content = "id_dav,cpf,full_name\n12345,12345678901,Test CSV Member"
        
        # Upload CSV
        response = admin_client.post('/admin/carregar-csv', data={
            'csv_file': (io.BytesIO(csv_content.encode()), 'test.csv')
        })
        
        assert response.status_code == 302  # Should redirect after upload
        
        # Check that CVS member was created
        cvs_member = CVSMember.query.filter_by(cpf="12345678901").first()
        assert cvs_member is not None
        assert cvs_member.full_name == "Test CSV Member"
    
    def test_csv_upload_with_invalid_data(self, admin_client, app_context):
        """Test uploading invalid CSV data"""
        # Create invalid CSV content
        csv_content = "invalid,columns,here\n12345,12345678901,Test CSV Member"
        
        # Upload CSV
        response = admin_client.post('/admin/carregar-csv', data={
            'csv_file': (io.BytesIO(csv_content.encode()), 'test.csv')
        })
        
        # Should handle invalid data gracefully
        assert response.status_code == 302
    
    def test_csv_upload_without_file(self, admin_client):
        """Test uploading without file"""
        response = admin_client.post('/admin/carregar-csv')
        assert response.status_code == 302  # Should redirect with error


class TestAdminMemberManagement:
    """Test member management functionality"""
    
    def test_add_member(self, admin_client, app_context):
        """Test adding a new member"""
        response = admin_client.post('/admin/adicionar-membro', data={
            'id_dav': '12345',
            'cpf': '12345678901',
            'full_name': 'New Test Member'
        })
        
        assert response.status_code == 302  # Should redirect after adding
        
        # Check that member was created
        member = CVSMember.query.filter_by(cpf="12345678901").first()
        assert member is not None
        assert member.full_name == "New Test Member"
    
    def test_edit_member(self, admin_client, app_context):
        """Test editing an existing member"""
        # Create a member
        member = CVSMember(
            id_dav="12345",
            cpf="12345678901",
            full_name="Original Name"
        )
        db.session.add(member)
        db.session.commit()
        
        # Edit the member
        response = admin_client.post('/admin/editar-membro', data={
            'member_id': str(member.id),
            'id_dav': '12345',
            'cpf': '12345678901',
            'full_name': 'Updated Name'
        })
        
        assert response.status_code == 302  # Should redirect after editing
        
        # Check that member was updated
        updated_member = CVSMember.query.get(member.id)
        assert updated_member.full_name == "Updated Name"
    
    def test_delete_member(self, admin_client, app_context):
        """Test deleting a member"""
        # Create a member
        member = CVSMember(
            id_dav="12345",
            cpf="12345678901",
            full_name="Delete Test Member"
        )
        db.session.add(member)
        db.session.commit()
        
        # Delete the member
        response = admin_client.post(f'/admin/excluir-membro/{member.id}')
        
        assert response.status_code == 302  # Should redirect after deleting
        
        # Check that member was deleted
        deleted_member = CVSMember.query.get(member.id)
        assert deleted_member is None
    
    def test_delete_all_members(self, admin_client, app_context):
        """Test deleting all members"""
        # Create multiple members
        members = []
        for i in range(3):
            member = CVSMember(
                id_dav=f"1234{i}",
                cpf=f"1234567890{i}",
                full_name=f"Test Member {i}"
            )
            db.session.add(member)
            members.append(member)
        
        db.session.commit()
        
        # Delete all members
        response = admin_client.post('/admin/excluir-todos-membros')
        
        assert response.status_code == 302  # Should redirect after deleting
        
        # Check that all members were deleted
        for member in members:
            deleted_member = CVSMember.query.get(member.id)
            assert deleted_member is None


class TestAdminPatientManagement:
    """Test patient management functionality"""
    
    def test_view_patients_data(self, admin_client, app_context, confirmed_user):
        """Test viewing patients data for a professional"""
        # Create a patient
        patient = Patient(
            name="Admin Test Patient",
            email="admin.test@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        response = admin_client.get(f'/admin/patients-data/{confirmed_user.id}')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        
        # Should show patient information
        assert 'Admin Test Patient' in content
        assert 'admin.test@example.com' in content
    
    def test_delete_patient(self, admin_client, app_context, confirmed_user):
        """Test deleting a patient"""
        # Create a patient
        patient = Patient(
            name="Delete Test Patient",
            email="delete.test@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()
        
        # Delete the patient
        response = admin_client.post(f'/admin/delete-patient/{patient.id}')
        
        assert response.status_code == 302  # Should redirect after deleting
        
        # Check that patient was deleted
        deleted_patient = Patient.query.get(patient.id)
        assert deleted_patient is None
    
    def test_delete_all_patients_for_professional(self, admin_client, app_context, confirmed_user):
        """Test deleting all patients for a professional"""
        # Create multiple patients
        patients = []
        for i in range(3):
            patient = Patient(
                name=f"Delete All Test Patient {i}",
                email=f"deleteall.test{i}@example.com",
                professional_id=confirmed_user.id
            )
            db.session.add(patient)
            patients.append(patient)
        
        db.session.commit()
        
        # Delete all patients for the professional
        response = admin_client.post(f'/admin/delete-all-patients/{confirmed_user.id}')
        
        assert response.status_code == 302  # Should redirect after deleting
        
        # Check that all patients were deleted
        for patient in patients:
            deleted_patient = Patient.query.get(patient.id)
            assert deleted_patient is None


class TestAdminSettings:
    """Test admin settings functionality"""
    
    def test_settings_page_access(self, admin_client):
        """Test accessing settings page"""
        response = admin_client.get('/admin/configuracoes')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        
        # Should show settings content
        assert 'configurações' in content.lower() or 'settings' in content.lower()
    
    def test_test_email_functionality(self, admin_client):
        """Test email testing functionality"""
        response = admin_client.get('/admin/testar-email')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        
        # Should show email test form
        assert 'email' in content.lower() or 'testar' in content.lower()
    
    def test_send_test_email(self, admin_client):
        """Test sending test email"""
        response = admin_client.post('/admin/testar-email', data={
            'recipient_email': 'test@example.com',
            'subject': 'Test Email',
            'message': 'This is a test email'
        })
        
        # Should handle email sending (may redirect or show success message)
        assert response.status_code in [200, 302]


class TestAdminDataImport:
    """Test data import functionality"""
    
    def test_data_import_page_access(self, admin_client):
        """Test accessing data import page"""
        response = admin_client.get('/admin/importar-dados')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        
        # Should show import content
        assert 'importar' in content.lower() or 'import' in content.lower()


class TestAdminErrorHandling:
    """Test admin error handling"""
    
    def test_admin_with_database_error(self, admin_client, monkeypatch):
        """Test admin handles database errors gracefully"""
        # This would require mocking the database operations to raise exceptions
        # For now, just test that the page loads normally
        response = admin_client.get('/admin/database-manager')
        assert response.status_code == 200
    
    def test_admin_with_csv_upload_error(self, admin_client, monkeypatch):
        """Test admin handles CSV upload errors gracefully"""
        # Create invalid CSV content
        csv_content = "invalid,data,format"
        
        # Upload CSV
        response = admin_client.post('/admin/carregar-csv', data={
            'csv_file': (io.BytesIO(csv_content.encode()), 'test.csv')
        })
        
        # Should handle the error gracefully
        assert response.status_code == 302
    
    def test_admin_with_member_management_error(self, admin_client, app_context):
        """Test admin handles member management errors gracefully"""
        # Try to delete non-existent member
        response = admin_client.post('/admin/excluir-membro/99999')
        
        # Should handle the error gracefully
        assert response.status_code == 302 