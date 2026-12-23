"""
Integration tests for admin operations with disposable database records
"""

import unittest

import pytest
from unittest.mock import patch
from app.services.admin_service import AdminService
from app.models import User, CVSMember, Patient, FormResult, UserResponse, OTPCode, ResultEmailLog
from app.extensions import db
from tests.support.patient_deletion import (AccountRecords, PatientDeletionRecords, check_account_deletion, check_account_rollback,
                                            check_administrator_is_refused, check_deletion, check_rollback, member_ids)


class TestAdminService:
    """Test AdminService business logic"""

    @pytest.fixture
    def admin_service(self):
        """Create AdminService instance for testing"""
        return AdminService()

    @pytest.fixture
    def sample_user_data(self):
        """Sample user data for testing"""
        return {
            'full_name': 'Test User',
            'cpf': '123.456.789-01',
            'email': 'test@example.com',
            'is_admin': False,
            'is_cvs_member': True
        }

    @pytest.fixture
    def sample_cvs_member_data(self):
        """Sample CVS member data for testing"""
        return {
            'id_dav': 'test-id-dav',
            'cpf': '123.456.789-01',
            'full_name': 'Test CVS Member'
        }


class TestAdminServiceMemberManagement(TestAdminService):
    """Test member management functionality"""

    def test_get_members_data_empty(self, admin_service, app_context):
        """Test getting members data when no members exist"""
        result = admin_service.get_members_data()

        assert 'all_members' in result
        assert 'cvs_members_list' in result
        assert 'registered_users' in result
        assert result['all_members'] == []
        assert result['cvs_members_list'] == []
        assert result['registered_users'] == []

    def test_get_members_data_with_users(self, admin_service, app_context, confirmed_user):
        """Test getting members data with existing users"""
        result = admin_service.get_members_data()

        assert len(result['all_members']) == 1
        assert len(result['registered_users']) == 1

        # Check that the confirmed user is in the results
        user_found = any(member['email'] == confirmed_user.email for member in result['all_members'])
        assert user_found

    def test_get_members_data_with_cvs_members(self, admin_service, app_context):
        """Test getting members data with CVS members"""
        # Create a CVS member
        cvs_member = CVSMember(
            id_dav="test-id",
            cpf="987.654.321-00",
            full_name="Test CVS Member"
        )
        db.session.add(cvs_member)
        db.session.commit()

        result = admin_service.get_members_data()

        assert len(result['cvs_members_list']) >= 1
        cvs_found = any(member['full_name'] == 'Test CVS Member' for member in result['cvs_members_list'])
        assert cvs_found

    def test_get_members_data_cvs_status_accuracy(self, admin_service, app_context):
        """Test that get_members_data returns accurate CVS member status"""
        # Create a user with id_dav but not marked as CVS member
        user_with_id_dav = User(
            email="test1@example.com",
            full_name="User With ID DAV",
            cpf="111.222.333-44",
            is_cvs_member=False,  # Not a CVS member
            is_admin=False
        )
        db.session.add(user_with_id_dav)

        # Create a CVSMember record for this user (simulating imported data)
        cvs_member = CVSMember(
            id_dav="TEST123",
            cpf="111.222.333-44",
            full_name="User With ID DAV"
        )
        db.session.add(cvs_member)

        # Create a user marked as CVS member
        user_cvs_member = User(
            email="test2@example.com",
            full_name="CVS Member User",
            cpf="555.666.777-88",
            is_cvs_member=True,  # Is a CVS member
            is_admin=False
        )
        db.session.add(user_cvs_member)

        # Create CVSMember record for this user
        cvs_member2 = CVSMember(
            id_dav="TEST456",
            cpf="555.666.777-88",
            full_name="CVS Member User"
        )
        db.session.add(cvs_member2)

        db.session.commit()

        result = admin_service.get_members_data()

        # Find the users in the results
        user1_data = next((m for m in result['all_members'] if m['cpf'] == '111.222.333-44'), None)
        user2_data = next((m for m in result['all_members'] if m['cpf'] == '555.666.777-88'), None)

        assert user1_data is not None
        assert user2_data is not None

        # User with id_dav but not CVS member should show is_cvs=False
        assert user1_data['is_cvs'] is False
        assert user1_data['id_dav'] == 'TEST123'  # id_dav should still be present

        # User marked as CVS member should show is_cvs=True
        assert user2_data['is_cvs'] is True
        assert user2_data['id_dav'] == 'TEST456'

    def test_get_members_data_search(self, admin_service, app_context):
        """Test search functionality in get_members_data"""
        # Create test data
        cvs_member = CVSMember(
            id_dav="search-test",
            cpf="111.222.333-44",
            full_name="Search Test Member"
        )
        db.session.add(cvs_member)
        db.session.commit()

        # Search by name
        result = admin_service.get_members_data(search_query="Search Test")
        assert len(result['cvs_members_list']) >= 1
        assert any(member['full_name'] == 'Search Test Member' for member in result['cvs_members_list'])

        # Search by CPF
        result = admin_service.get_members_data(search_query="111.222.333")
        assert len(result['cvs_members_list']) >= 1
        assert any(member['cpf'] == '111.222.333-44' for member in result['cvs_members_list'])

    def test_get_member_counts(self, admin_service, app_context):
        db.session.add_all([
            CVSMember(cpf="123.456.789-01", full_name="First synthetic member"),
            CVSMember(cpf="987.654.321-00", full_name="Second synthetic member"),
            User(email="registered@example.test", full_name="Synthetic user",
                 cpf="111.222.333-44", is_cvs_member=False),
        ])
        db.session.commit()
        assert admin_service.get_member_counts() == (2, 1, 3)

    @patch('app.blueprints.auth.utils.validate_cpf')
    def test_add_member_success(self, mock_validate_cpf, admin_service, app_context, sample_user_data):
        """Test successful member addition"""
        mock_validate_cpf.return_value = {'valid': True, 'cpf': '123.456.789-01'}

        with patch.object(admin_service.cache_service, 'invalidate_member_caches') as invalidate:
            success, message = admin_service.add_member(sample_user_data)
        invalidate.assert_called_once()
        assert success is True
        assert 'adicionado com sucesso' in message

        # Verify user was created
        user = User.query.filter_by(cpf='123.456.789-01').first()
        assert user is not None
        assert user.full_name == 'Test User'
        assert user.is_cvs_member is True

    def test_add_member_missing_required_fields(self, admin_service, app_context):
        """Test adding member with missing required fields"""
        incomplete_data = {'full_name': 'Test User'}  # Missing CPF

        success, message = admin_service.add_member(incomplete_data)

        assert success is False
        assert 'obrigatórios' in message

    @patch('app.blueprints.auth.utils.validate_cpf')
    def test_add_member_invalid_cpf(self, mock_validate_cpf, admin_service, app_context, sample_user_data):
        """Test adding member with invalid CPF"""
        mock_validate_cpf.return_value = {'valid': False, 'message': 'CPF inválido'}

        success, message = admin_service.add_member(sample_user_data)

        assert success is False
        assert 'CPF inválido' in message

    @patch('app.blueprints.auth.utils.validate_cpf')
    def test_add_member_duplicate_email(self, mock_validate_cpf, admin_service, app_context, sample_user_data, confirmed_user):
        """Test adding member with duplicate email"""
        mock_validate_cpf.return_value = {'valid': True, 'cpf': '123.456.789-01'}
        sample_user_data['email'] = confirmed_user.email  # Use existing email

        success, message = admin_service.add_member(sample_user_data)

        assert success is False
        assert 'já existe' in message

    @patch('app.blueprints.auth.utils.validate_cpf')
    def test_edit_member_success(self, mock_validate_cpf, admin_service, app_context, confirmed_user):
        """Test successful member editing"""
        mock_validate_cpf.return_value = {'valid': True, 'cpf': confirmed_user.cpf}

        edit_data = {
            'member_id': f'user_{confirmed_user.id}',
            'full_name': 'Updated Name',
            'cpf': confirmed_user.cpf,
            'email': 'updated@example.com',
            'is_admin': True,
            'is_cvs_member': True
        }

        success, message = admin_service.edit_member(edit_data)

        assert success is True
        assert 'atualizado com sucesso' in message

        # Verify changes were applied
        db.session.refresh(confirmed_user)
        assert confirmed_user.full_name == 'Updated Name'
        assert confirmed_user.is_admin is True

    def test_edit_member_not_found(self, admin_service, app_context):
        """Test editing non-existent member"""
        edit_data = {
            'member_id': 'user_99999',
            'full_name': 'Test',
            'cpf': '123.456.789-01'
        }

        success, message = admin_service.edit_member(edit_data)

        assert success is False
        assert 'não encontrado' in message

    @patch('app.blueprints.auth.utils.validate_cpf')
    def test_edit_member_cvs_checkbox_behavior_with_id_dav(self, mock_validate_cpf, admin_service, app_context, confirmed_user):
        """Test that CVS member checkbox state is respected even when id_dav is present"""
        mock_validate_cpf.return_value = {'valid': True, 'cpf': confirmed_user.cpf}

        # First, make user a CVS member with id_dav
        edit_data = {
            'member_id': f'user_{confirmed_user.id}',
            'full_name': 'Test User',
            'cpf': confirmed_user.cpf,
            'email': confirmed_user.email,
            'id_dav': 'TEST123',
            'is_admin': False,
            'is_cvs_member': True  # Explicitly set as CVS member
        }

        success, message = admin_service.edit_member(edit_data)
        assert success is True

        # Verify user is CVS member and CVSMember record exists
        db.session.refresh(confirmed_user)
        assert confirmed_user.is_cvs_member is True

        cvs_member = CVSMember.query.filter_by(cpf=confirmed_user.cpf).first()
        assert cvs_member is not None
        assert cvs_member.id_dav == 'TEST123'

        # Now uncheck CVS member checkbox (should remove CVS member status)
        edit_data['is_cvs_member'] = False  # Explicitly uncheck

        success, message = admin_service.edit_member(edit_data)
        assert success is True

        # Verify user is no longer CVS member
        db.session.refresh(confirmed_user)
        assert confirmed_user.is_cvs_member is False

        # CVSMember record and id_dav are kept (only is_cvs_member flag is false)
        cvs_member = CVSMember.query.filter_by(cpf=confirmed_user.cpf).first()
        assert cvs_member is not None
        assert cvs_member.id_dav == 'TEST123'

    @patch('app.blueprints.auth.utils.validate_cpf')
    def test_edit_member_cvs_checkbox_behavior_without_id_dav(self, mock_validate_cpf, admin_service, app_context, confirmed_user):
        """Test CVS member checkbox behavior when no id_dav is present"""
        mock_validate_cpf.return_value = {'valid': True, 'cpf': confirmed_user.cpf}

        # Start with user not being CVS member
        confirmed_user.is_cvs_member = False
        db.session.commit()

        # Check CVS member checkbox (should create CVSMember record)
        edit_data = {
            'member_id': f'user_{confirmed_user.id}',
            'full_name': 'Test User',
            'cpf': confirmed_user.cpf,
            'email': confirmed_user.email,
            'id_dav': '',  # No id_dav
            'is_admin': False,
            'is_cvs_member': True  # Explicitly check CVS member
        }

        success, message = admin_service.edit_member(edit_data)
        assert success is True

        # Verify user is now CVS member
        db.session.refresh(confirmed_user)
        assert confirmed_user.is_cvs_member is True

        # CVSMember record should be created
        cvs_member = CVSMember.query.filter_by(cpf=confirmed_user.cpf).first()
        assert cvs_member is not None
        assert cvs_member.id_dav is None  # No id_dav provided

    @patch('app.blueprints.auth.utils.validate_cpf')
    def test_add_member_cvs_checkbox_behavior(self, mock_validate_cpf, admin_service, app_context):
        """Test CVS member checkbox behavior when adding new members"""

        # Test adding member with id_dav but CVS member unchecked
        mock_validate_cpf.return_value = {'valid': True, 'cpf': '123.456.789-01'}
        member_data = {
            'full_name': 'Test User',
            'cpf': '12345678901',
            'email': 'test@example.com',
            'id_dav': 'TEST123',
            'is_admin': False,
            'is_cvs_member': False  # Explicitly unchecked
        }

        success, message = admin_service.add_member(member_data)
        assert success is True

        # Verify user is not CVS member
        user = User.query.filter_by(cpf='123.456.789-01').first()
        assert user is not None
        assert user.is_cvs_member is False

        # CVSMember record should not be created
        cvs_member = CVSMember.query.filter_by(cpf='123.456.789-01').first()
        assert cvs_member is None

        # Test adding member with CVS member checked (use different CPF)
        mock_validate_cpf.return_value = {'valid': True, 'cpf': '987.654.321-00'}
        member_data2 = {
            'full_name': 'Test User 2',
            'cpf': '98765432100',
            'email': 'test2@example.com',
            'id_dav': 'TEST456',
            'is_admin': False,
            'is_cvs_member': True  # Explicitly checked
        }

        success, message = admin_service.add_member(member_data2)
        assert success is True

        # Verify user is CVS member
        user2 = User.query.filter_by(cpf='987.654.321-00').first()
        assert user2 is not None
        assert user2.is_cvs_member is True

        # CVSMember record should be created
        cvs_member2 = CVSMember.query.filter_by(cpf='987.654.321-00').first()
        assert cvs_member2 is not None
        assert cvs_member2.id_dav == 'TEST456'

    def test_delete_member_user_success(self, admin_service, app_context, confirmed_user):
        """Test successful user deletion"""
        user_id = confirmed_user.id

        success, message = admin_service.delete_member(f'user_{user_id}')

        assert success is True
        assert 'excluído com sucesso' in message

        # Verify user was deleted
        deleted_user = db.session.get(User, user_id)
        assert deleted_user is None

    def test_delete_member_cvs_success(self, admin_service, app_context):
        """Test successful CVS member deletion"""
        # Create CVS member
        cvs_member = CVSMember(
            id_dav="delete-test",
            cpf="999.888.777-66",
            full_name="Delete Test Member"
        )
        db.session.add(cvs_member)
        db.session.commit()

        success, message = admin_service.delete_member(str(cvs_member.id))

        assert success is True
        assert 'excluído com sucesso' in message

        # Verify CVS member was deleted
        deleted_member = db.session.get(CVSMember, cvs_member.id)
        assert deleted_member is None

    def test_delete_member_not_found(self, admin_service, app_context):
        """Test deleting non-existent member"""
        success, message = admin_service.delete_member('user_99999')

        assert success is False
        assert message == 'Não foi possível excluir o membro. Tente novamente.'

    def test_delete_all_members_preserves_admins(self, admin_service, app_context, admin_user):
        """Test delete_all_members removes non-admins but preserves admin users."""
        non_admin = User(
            email="nonadmin@example.com",
            cpf="777.888.999-00",
            full_name="Non Admin",
            is_admin=False,
            is_confirmed=True,
        )
        non_admin.set_password("Pass123!")
        db.session.add(non_admin)
        db.session.commit()
        non_admin_id = non_admin.id
        admin_id = admin_user.id
        success, message = admin_service.delete_all_members()
        assert success is True
        assert db.session.get(User, non_admin_id) is None
        assert db.session.get(User, admin_id) is not None
        assert "administrador" in message.lower() or "preservado" in message.lower() or "excluídos" in message.lower()

    def test_delete_all_members_empty(self, admin_service, app_context):
        """Test delete_all_members when no non-admin users (no-op or empty)."""
        success, message = admin_service.delete_all_members()
        assert success is True
        assert isinstance(message, str)


class TestAdminServicePatientManagement(TestAdminService):
    """Test patient management functionality"""

    def test_get_patients_data_empty(self, admin_service, app_context):
        """Test getting patients data when no patients exist"""
        patients_data, total_count = admin_service.get_patients_data()

        assert isinstance(patients_data, dict)
        assert total_count == 0
        assert len(patients_data) == 0

    def test_get_patients_data_with_patients(self, admin_service, app_context, confirmed_user):
        """Test getting patients data with existing patients"""
        # Create a patient
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        patients_data, total_count = admin_service.get_patients_data()

        assert total_count == 1
        assert confirmed_user.id in patients_data
        assert patients_data[confirmed_user.id]['patient_count'] == 1

    def test_get_patients_data_for_professional_empty(self, admin_service, app_context, confirmed_user):
        """Test getting patient data for professional with no patients"""
        result = admin_service.get_patients_data_for_professional(confirmed_user.id)

        assert result['success'] is True
        assert result['patients'] == []
        assert result['professional']['id'] == confirmed_user.id

    def test_get_patients_data_for_professional_with_patients(self, admin_service, app_context, confirmed_user):
        """Test getting patient data for professional with patients"""
        # Create a patient
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        result = admin_service.get_patients_data_for_professional(confirmed_user.id)

        assert result['success'] is True
        assert len(result['patients']) >= 1
        assert result['patients'][0]['name'] == 'Test Patient'

    def test_get_patients_data_for_professional_not_found(self, admin_service, app_context):
        """Test getting patient data for non-existent professional"""
        result = admin_service.get_patients_data_for_professional(99999)

        assert result['success'] is False
        assert result['message'] == 'Não foi possível buscar os dados dos pacientes. Tente novamente.'

    def test_delete_patient_success(self, admin_service, app_context, confirmed_user):
        """Test successful patient deletion"""
        # Create a patient
        patient = Patient(
            name="Delete Test Patient",
            email="delete@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        success, message = admin_service.delete_patient(patient.id, confirmed_user.id)

        assert success is True
        assert 'deleted successfully' in message

        # Verify patient was deleted
        deleted_patient = db.session.get(Patient, patient.id)
        assert deleted_patient is None

    def test_delete_patient_not_found(self, admin_service, app_context, confirmed_user):
        """Test deleting non-existent patient"""
        success, message = admin_service.delete_patient(99999, confirmed_user.id)

        assert success is False
        assert 'not found' in message

    def test_delete_patients_for_professional_success(self, admin_service, app_context, confirmed_user):
        """Test successful bulk patient deletion"""
        # Create multiple patients
        for i in range(3):
            patient = Patient(
                name=f"Patient {i}",
                email=f"patient{i}@example.com",
                professional_id=confirmed_user.id
            )
            db.session.add(patient)
        db.session.commit()

        success, count, message = admin_service.delete_patients_for_professional(confirmed_user.id)

        assert success is True
        assert count == 3
        assert 'Deleted 3 patients' in message

        # Verify all patients were deleted
        remaining_patients = Patient.query.filter_by(professional_id=confirmed_user.id).count()
        assert remaining_patients == 0

    def test_delete_patients_for_professional_not_found(self, admin_service, app_context):
        """Test bulk deletion for non-existent professional"""
        success, count, message = admin_service.delete_patients_for_professional(99999)

        assert success is False
        assert count == 0
        assert 'not found' in message


@pytest.mark.parametrize('bulk', [False, True])
@pytest.mark.parametrize('check', [check_deletion, check_rollback])
def test_patient_deletion_and_its_answers(app_context, check, bulk):
    check(unittest.TestCase(), PatientDeletionRecords(), bulk)


@pytest.mark.parametrize('check', [check_account_deletion, check_account_rollback])
def test_deleting_all_members(app_context, check):
    check(unittest.TestCase(), AccountRecords())


@pytest.mark.parametrize('kind', [0, 1, 2], ids=['account', 'cvs-member-with-account', 'cvs-member-alone'])
def test_deleting_one_member(app_context, kind):
    records = AccountRecords()
    check_account_deletion(unittest.TestCase(), records, member_ids(records)[kind])


@pytest.mark.parametrize('kind', [0, 1], ids=['account', 'cvs-member-with-account'])
def test_failing_to_delete_one_member_restores_every_row(app_context, kind):
    records = AccountRecords()
    check_account_rollback(unittest.TestCase(), records, member_ids(records)[kind])


def test_an_administrator_cannot_be_deleted_as_a_member(app_context):
    check_administrator_is_refused(unittest.TestCase(), AccountRecords())


class TestAdminServiceDataValidation(TestAdminService):
    """Test data validation functionality"""

    def test_validate_data_integrity_clean(self, admin_service, app_context):
        """Test data integrity validation with clean data"""
        issues = admin_service.validate_data_integrity()

        assert issues == []

    def test_validate_data_integrity_with_orphans(self, admin_service, app_context):
        """Test data integrity validation with orphaned records"""
        # Create orphaned form result (patient_id that doesn't exist)
        form_result = FormResult(
            form_name='form1',
            user_identifier='orphan@example.com',
            professional_id='999',
            patient_id=99999  # Non-existent patient
        )
        db.session.add(form_result)
        db.session.commit()

        issues = admin_service.validate_data_integrity()

        assert len(issues) >= 1
        assert any('orphaned form results' in issue for issue in issues)

    def test_repair_data_inconsistencies(self, admin_service, app_context):
        """Test repairing data inconsistencies"""
        # Create orphaned form result
        form_result = FormResult(
            form_name='form1',
            user_identifier='orphan@example.com',
            professional_id='999',
            patient_id=99999
        )
        db.session.add(form_result)
        db.session.commit()

        repair_counts = admin_service.repair_data_inconsistencies()

        assert isinstance(repair_counts, dict)
        assert 'orphaned_form_results' in repair_counts
        assert repair_counts['orphaned_form_results'] >= 1

        # Verify orphaned record was deleted
        remaining_orphans = FormResult.query.filter_by(patient_id=99999).count()
        assert remaining_orphans == 0

    def test_get_data_integrity_report(self, admin_service, app_context):
        """Test generating data integrity report"""
        report = admin_service.get_data_integrity_report()

        assert isinstance(report, dict)
        assert 'timestamp' in report
        assert 'total_patients' in report
        assert 'total_form_results' in report
        assert 'total_users' in report
        assert 'integrity_issues' in report
        assert 'issue_count' in report
        assert 'status' in report
        assert report['status'] == 'healthy'
        assert report['issue_count'] == 0
        assert report['integrity_issues'] == []
