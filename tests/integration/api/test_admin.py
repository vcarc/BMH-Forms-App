"""
Test admin functionality for BMH Forms App
Tests database management, CSV import, member management, and settings
"""

import pytest
import io
from datetime import datetime, timedelta
from unittest.mock import patch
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
        response = authenticated_client.get('/admin/database-manager')
        assert response.status_code == 302
        assert response.location == '/home/'

    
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





class TestAdminMemberManagement:
    """Test member management functionality"""
    
    def test_add_member(self, admin_client, app_context):
        """Test adding a new member"""
        response = admin_client.post('/admin/adicionar-membro', data={
            'id_dav': '12345',
            'cpf': '12345678901',
            'full_name': 'New Test Member',
            'is_cvs_member': 'on'
        })
        
        assert response.status_code == 302  # Should redirect after adding
        
        # Check that member was created
        member = CVSMember.query.filter_by(full_name="New Test Member").first()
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
        updated_member = db.session.get(CVSMember, member.id)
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
        deleted_member = db.session.get(CVSMember, member.id)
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
        
        member_ids = [member.id for member in members]
        # Delete all members
        response = admin_client.post('/admin/excluir-todos-membros')
        
        assert response.status_code == 302  # Should redirect after deleting
        
        # Check that all members were deleted
        for member_id in member_ids:
            deleted_member = db.session.get(CVSMember, member_id)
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
        
        assert response.status_code == 200
        assert response.json['success'] is True
        
        # Check that patient was deleted
        deleted_patient = db.session.get(Patient, patient.id)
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
        
        assert response.status_code == 200
        assert response.json['success'] is True
        
        # Check that all patients were deleted
        for patient in patients:
            deleted_patient = db.session.get(Patient, patient.id)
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
    
    @pytest.mark.parametrize("sent", [True, False])
    def test_send_test_email(self, admin_client, sent):
        with patch('app.blueprints.admin.routes.send_test_email', return_value=sent) as send:
            response = admin_client.post('/admin/testar-email', data={
                'email': 'recipient@example.test', 'teste_assunto': 'Synthetic test',
            })
        assert response.status_code == 302
        assert response.location == '/admin/testar-email'
        send.assert_called_once_with(recipient_email='recipient@example.test',
                                     custom_subject='Synthetic test', custom_settings=None)
        with admin_client.session_transaction() as session:
            category, message = session['_flashes'][-1]
        assert category == ('success' if sent else 'error')


class TestAdminDataImport:
    """Test data import functionality"""
    
    def test_data_import_page_access(self, admin_client):
        """Test accessing data import page"""
        response = admin_client.get('/admin/importar')
        assert response.status_code == 200
        content = response.get_data(as_text=True)
        
        # Should show import content
        assert 'importar' in content.lower() or 'import' in content.lower()


class TestAdminErrorHandling:
    """Test admin error handling"""
    
    
    def test_admin_rejects_unsupported_import_file(self, admin_client):
        response = admin_client.post('/admin/importar-profissionais/validar',
            data={'csv_file': (io.BytesIO(b'not a spreadsheet'), 'invalid.exe')})
        assert response.status_code == 302
        assert response.location.endswith('/admin/importar#profissionais')
        assert CVSMember.query.count() == 0

    
    def test_admin_with_member_management_error(self, admin_client, app_context):
        """Test admin handles member management errors gracefully"""
        # Try to delete non-existent member
        response = admin_client.post('/admin/excluir-membro/99999')
        
        # Should handle the error gracefully
        assert response.status_code == 302

@pytest.mark.parametrize('action', ['add_member', 'edit_member', 'delete_member', 'delete_all_members', 'delete_patient', 'delete_all_patients'])
def test_non_admin_cannot_mutate_admin_records(authenticated_client, app_context, sample_cvs_member, sample_patient, action):
    routes = {
        'add_member': '/admin/adicionar-membro', 'edit_member': '/admin/editar-membro',
        'delete_member': f'/admin/excluir-membro/{sample_cvs_member.id}',
        'delete_all_members': '/admin/excluir-todos-membros',
        'delete_patient': f'/admin/delete-patient/{sample_patient.id}',
        'delete_all_patients': f'/admin/delete-all-patients/{sample_patient.professional_id}',
    }
    response = authenticated_client.post(routes[action], data={
        'member_id': sample_cvs_member.id, 'full_name': 'Unauthorized edit',
        'id_dav': 'UNAUTHORIZED', 'cpf': '11111111111', 'is_cvs_member': 'on',
    })
    assert response.status_code == 302 and response.location == '/home/'
    db.session.expire_all()
    assert CVSMember.query.count() == 1
    assert db.session.get(CVSMember, sample_cvs_member.id).full_name == 'João Silva Santos'
    assert db.session.get(Patient, sample_patient.id).name == 'Maria Santos'
