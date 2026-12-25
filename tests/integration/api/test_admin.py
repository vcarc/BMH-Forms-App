"""
Test admin functionality for BMH Forms App
Tests database management, CSV import, member management, and settings
"""

import pytest
import re
from uuid import uuid4
from unittest.mock import patch
from app.models import User, CVSMember, Patient
from app.extensions import db
from app.services.admin_service import AdminService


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
        assert member.cpf == '123.456.789-01'
        assert member.id_dav == '12345'
        user = User.query.filter_by(cpf=member.cpf).one()
        assert user.is_cvs_member is True
        assert user.is_admin is False
        assert user.is_preregistered is True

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

    def test_delete_all_members(self, admin_client, app_context, admin_user, confirmed_user):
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
        admin_id, user_id = admin_user.id, confirmed_user.id
        # Delete all members
        response = admin_client.post('/admin/excluir-todos-membros')

        assert response.status_code == 302  # Should redirect after deleting

        # Check that all members were deleted
        for member_id in member_ids:
            deleted_member = db.session.get(CVSMember, member_id)
            assert deleted_member is None
        assert CVSMember.query.count() == 0
        assert db.session.get(User, user_id) is None
        assert db.session.get(User, admin_id).is_admin is True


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
        assert response.is_json
        assert response.json['success'] is True
        assert response.json['professional']['id'] == confirmed_user.id
        assert [row['id'] for row in response.json['patients']] == [patient.id]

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


    def test_delete_all_patients_for_professional(self, admin_client, app_context, confirmed_user, admin_user):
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

        other = Patient(name='Unrelated synthetic patient', email='other@example.test',
                        professional_id=admin_user.id)
        db.session.add(other)
        db.session.commit()
        other_id = other.id

        # Delete all patients for the professional
        response = admin_client.post(f'/admin/delete-all-patients/{confirmed_user.id}')

        assert response.status_code == 200
        assert response.json['success'] is True
        assert response.json['count'] == 3
        assert db.session.get(Patient, other_id) is not None

        # Check that all patients were deleted
        for patient in patients:
            deleted_patient = db.session.get(Patient, patient.id)
            assert deleted_patient is None


class TestAdminSettings:
    """Test admin settings functionality"""

    def test_admin_pages_render_working_entrypoints(self, admin_client):
        pages = {
            '/admin/configuracoes': '/admin/testar-email',
            '/admin/testar-email': 'name="email"',
            '/admin/importar': 'name="csv_file"',
        }
        for path, expected in pages.items():
            response = admin_client.get(path)
            assert response.status_code == 200
            assert expected in response.get_data(as_text=True)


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


class TestAdminErrorHandling:
    """Test admin error handling"""




    def test_admin_with_member_management_error(self, admin_client, app_context):
        """Test admin handles member management errors gracefully"""
        # Try to delete non-existent member
        response = admin_client.post('/admin/excluir-membro/99999')

        assert response.status_code == 302
        assert response.location == '/admin/database-manager'
        with admin_client.session_transaction() as session:
            assert session['_flashes'][-1][0] == 'error'

@pytest.mark.parametrize('by_cpf', [False, True], ids=['account', 'cvs-member'])
def test_a_request_to_delete_an_administrator_changes_nothing(admin_client, admin_user, app_context, by_cpf):
    member = CVSMember(cpf=admin_user.cpf, full_name=admin_user.full_name)
    db.session.add(member)
    db.session.commit()
    admin_id, member_row = admin_user.id, member.id

    response = admin_client.post(f'/admin/excluir-membro/{member_row if by_cpf else f"user_{admin_id}"}')

    assert response.status_code == 302
    with admin_client.session_transaction() as session:
        assert tuple(session['_flashes'][-1]) == ('error', AdminService.ADMIN_DELETION_REFUSED)
    db.session.expire_all()
    assert db.session.get(User, admin_id).is_admin
    assert db.session.get(CVSMember, member_row) is not None


@pytest.mark.parametrize('logged_in', [False, True], ids=['anonymous', 'non-admin'])
def test_admin_access_rejects_unauthorized_requests(client, confirmed_user, sample_cvs_member, sample_patient, logged_in):
    if logged_in:
        with client.session_transaction() as session:
            session['user_email'] = confirmed_user.email
            session['user_id'] = confirmed_user.id
            session['is_admin'] = False
    member_id, patient_id = sample_cvs_member.id, sample_patient.id
    member_name, patient_name = sample_cvs_member.full_name, sample_patient.name
    data = {
        'member_id': member_id, 'full_name': 'Unauthorized edit',
        'id_dav': 'UNAUTHORIZED', 'cpf': '11111111111', 'is_cvs_member': 'on',
    }
    mutations = [
        '/admin/adicionar-membro', '/admin/editar-membro',
        f'/admin/excluir-membro/{member_id}', '/admin/excluir-todos-membros',
        f'/admin/delete-patient/{patient_id}',
        f'/admin/delete-all-patients/{sample_patient.professional_id}',
    ]
    response = client.get('/admin/database-manager')
    expected = '/home/' if logged_in else '/login'
    assert response.status_code == 302
    assert response.location == expected
    for path in mutations:
        response = client.post(path, data=data)
        assert response.status_code == 302
        assert response.location == expected
        db.session.expire_all()
        assert CVSMember.query.count() == 1
        assert db.session.get(CVSMember, member_id).full_name == member_name
        assert db.session.get(Patient, patient_id).name == patient_name
        assert User.query.count() == 1


def test_database_manager_filters_and_searches_records(admin_client, confirmed_user):
    marker = uuid4().hex[:10]
    member = CVSMember(id_dav=marker, cpf='222.333.444-55', full_name=f'Synthetic Member {marker}')
    db.session.add(member)
    db.session.commit()
    response = admin_client.get('/admin/database-manager')
    assert response.status_code == 200
    assert member.full_name in response.get_data(as_text=True)
    assert confirmed_user.email in response.get_data(as_text=True)
    assert response.cache_control.no_store is True
    for query in (marker, member.cpf):
        response = admin_client.get('/admin/database-manager', query_string={'search': query})
        content = response.get_data(as_text=True)
        assert response.status_code == 200
        assert member.full_name in content
        assert confirmed_user.email not in content
    response = admin_client.get('/admin/database-manager', query_string={'search': 'no-match-' + marker})
    content = response.get_data(as_text=True)
    assert member.full_name not in content
    assert confirmed_user.email not in content
    for kind, table_id, included, excluded in (
        ('cvs', 'cvs-members-table', member.full_name, confirmed_user.email),
        ('registered', 'non-cvs-members-table', confirmed_user.email, member.full_name),
    ):
        response = admin_client.get('/admin/database-manager', query_string={'type': kind})
        assert response.status_code == 200
        table = re.search(r'<div id="' + table_id + r'" class="([^"]*)">(.*?)</table>',
                          response.get_data(as_text=True), re.S)
        assert table is not None
        assert 'hidden' not in table.group(1).split()
        assert included in table.group(2)
        assert excluded not in table.group(2)



def test_the_application_has_no_phpmyadmin_gate_and_the_settings_page_has_no_link_to_it(admin_client):
    assert admin_client.get('/admin/phpmyadmin-auth').status_code == 404
    page = admin_client.get('/admin/configuracoes').get_data(as_text=True)
    assert 'phpmyadmin' not in page.lower()


def test_send_test_email_requires_recipient(admin_client):
    with patch('app.blueprints.admin.routes.send_test_email') as send:
        response = admin_client.post('/admin/testar-email', data={})
    assert response.status_code == 302
    assert response.location == '/admin/testar-email'
    send.assert_not_called()
    with admin_client.session_transaction() as session:
        assert session['_flashes'][-1][0] == 'error'


SAVED_MAIL = {'MAIL_SERVER': 'smtp.example.test', 'MAIL_PORT': 587, 'MAIL_USE_TLS': True, 'MAIL_USERNAME': 'saved-user',
              'MAIL_PASSWORD': 'SAVED-SECRET', 'MAIL_DEFAULT_SENDER': 'saved@example.test'}


@pytest.mark.parametrize('changed,password', [
    ({}, 'SAVED-SECRET'),
    ({'custom_mail_sender': 'other@example.test'}, 'SAVED-SECRET'),
    ({'custom_mail_server': 'attacker.example.test'}, None),
    ({'custom_mail_port': '2525'}, None),
    ({'custom_mail_use_tls': 'False'}, None),
    ({'custom_mail_username': 'another-user'}, None),
    ({'custom_mail_server': 'other.example.test', 'custom_mail_password': 'typed'}, 'typed'),
], ids=['saved', 'sender', 'server', 'port', 'no-tls', 'user', 'typed-password'])
def test_the_saved_mail_password_goes_only_to_the_saved_account(app, admin_client, monkeypatch, changed, password):
    for key, value in SAVED_MAIL.items():
        monkeypatch.setitem(app.config, key, value)
    form = {'email': 'recipient@example.test', 'use_custom': 'true', 'custom_mail_server': 'smtp.example.test',
            'custom_mail_port': '587', 'custom_mail_use_tls': 'True', 'custom_mail_username': 'saved-user',
            'custom_mail_password': '', 'custom_mail_sender': 'saved@example.test', **changed}
    with patch('app.blueprints.admin.routes.send_test_email', return_value=True) as send:
        assert admin_client.post('/admin/testar-email', data=form).status_code == 302
    assert send.call_args.kwargs['custom_settings']['MAIL_PASSWORD'] == password


def test_another_mail_server_without_a_password_is_never_contacted(app, admin_client, monkeypatch):
    for key, value in SAVED_MAIL.items():
        monkeypatch.setitem(app.config, key, value)
    with patch('app.email_service.smtplib.SMTP') as smtp:
        admin_client.post('/admin/testar-email', data={'email': 'recipient@example.test', 'use_custom': 'true',
                                                       'custom_mail_server': 'attacker.example.test'})
    smtp.assert_not_called()
