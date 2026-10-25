"""Registration validation responses and their connection to final submission."""

from uuid import uuid4

import pytest

from app.extensions import db
from app.models import User

PASSWORD = 'SyntheticPassword123!'


@pytest.fixture
def preregistered_user(app_context):
    marker = uuid4().hex[:12]
    name = ''.join(chr(ord('a') + int(character, 16)) for character in marker)
    user = User(cpf='555.444.333-22', email=f'preregistered-{marker}@example.com',
                full_name=f'Synthetic User {name}', is_preregistered=True)
    db.session.add(user)
    db.session.commit()
    return user


def validate(client, endpoint, **fields):
    response = client.post(endpoint, data=fields)
    assert response.status_code == 200
    assert response.is_json
    return response.get_json()


class TestCPFValidationEndpoint:
    def test_member_response_contains_badge_and_prefill_data(self, client, sample_cvs_member):
        data = validate(client, '/verificar-cpf', cpf=sample_cvs_member.cpf)
        assert data['valid'] is True
        assert data['is_member'] is True
        assert data['is_cvs_member'] is True
        assert data['name_readonly'] is True
        assert data['full_name'] == sample_cvs_member.full_name
        assert data['id_dav'] == sample_cvs_member.id_dav
        assert data.get('email') is None

    def test_preregistered_user_can_edit_prefilled_information(self, client, preregistered_user):
        data = validate(client, '/verificar-cpf', cpf=preregistered_user.cpf)
        assert data['valid'] is True
        assert data['user_exists'] is True
        assert data['email'] == preregistered_user.email
        assert data['full_name'] == preregistered_user.full_name
        assert data['name_readonly'] is False
        assert preregistered_user.password_hash is None

    def test_registered_cpf_cannot_register_again(self, client, sample_user):
        data = validate(client, '/verificar-cpf', cpf=sample_user.cpf)
        assert data['valid'] is False
        assert 'já existe' in data['message']

    def test_unknown_invalid_and_missing_identifiers_are_rejected(self, client):
        for fields in [
            {'cpf': '123.456.789-99'}, {'cpf': '000.000.000-00'},
            {'cpf': '<script>alert("xss")</script>'}, {'invalid_field': 'synthetic'},
        ]:
            data = validate(client, '/verificar-cpf', **fields)
            assert data['valid'] is False, fields
            assert not data.get('is_cvs_member', False)
            assert '<script>' not in str(data)
        assert User.query.count() == 0


class TestPasswordValidationEndpoint:
    def test_password_policy_is_exposed_through_json(self, client):
        for password, valid in [
            (PASSWORD, True), ('123', False), ('', False),
            ('password123!', False), ('Password123', False),
            ('PASSWORD123!', False), ('PasswordOnly!', False),
        ]:
            data = validate(client, '/verificar-senha', password=password)
            assert data['valid'] is valid, password
            assert data['message']


class TestEmailValidationEndpoint:
    def test_available_email(self, client):
        data = validate(client, '/verificar-email', email='available@example.com')
        assert data['valid'] is True
        assert data['email_exists'] is False

    def test_registered_email_returns_login_link(self, client, sample_user):
        from urllib.parse import parse_qs, urlsplit

        data = validate(client, '/verificar-email', email=sample_user.email)
        assert data['valid'] is False
        assert data['email_exists'] is True
        link = urlsplit(data['login_url'])
        assert link.path == '/login'
        assert parse_qs(link.query)['prefill_email'] == [sample_user.email]

    def test_invalid_empty_and_missing_email_are_rejected(self, client):
        for fields in [{'email': 'invalid-email'}, {'email': ''}, {'invalid_field': 'synthetic'}]:
            data = validate(client, '/verificar-email', **fields)
            assert data['valid'] is False
            assert data['email_exists'] is False
            assert data['message']

    def test_preregistered_email_can_complete_registration(self, client, preregistered_user):
        data = validate(client, '/verificar-email', email=preregistered_user.email)
        assert data['valid'] is True
        assert data['email_exists'] is True
        assert data['is_preregistered'] is True


class TestRegistrationWizardFlow:
    def test_validated_member_can_complete_registration(self, client, sample_cvs_member):
        email = f'wizard-{uuid4().hex}@example.com'
        identity = validate(client, '/verificar-cpf', cpf=sample_cvs_member.cpf)
        assert identity['valid'] is True
        assert validate(client, '/verificar-email', email=email)['valid'] is True
        assert validate(client, '/verificar-senha', password=PASSWORD)['valid'] is True
        response = client.post('/criar-conta', data={
            'cpf': sample_cvs_member.cpf, 'email': email,
            'full_name': identity['full_name'], 'password': PASSWORD,
            'confirm_password': PASSWORD, 'is_cvs_member': 'true', 'id_dav': identity['id_dav'],
        }, follow_redirects=True)
        assert response.status_code == 200
        assert 'sucesso' in response.get_data(as_text=True)
        user = User.query.filter_by(email=email).one()
        assert user.full_name == sample_cvs_member.full_name
        assert user.is_cvs_member is True
        assert user.is_admin is False
        assert user.is_confirmed is False
        assert user.check_password(PASSWORD)

    def test_preregistered_wizard_updates_the_existing_account(self, client, preregistered_user):
        identifier = preregistered_user.id
        identity = validate(client, '/verificar-cpf', cpf=preregistered_user.cpf)
        assert identity['valid'] is True
        assert validate(client, '/verificar-email', email=preregistered_user.email)['valid'] is True
        assert validate(client, '/verificar-senha', password=PASSWORD)['valid'] is True
        response = client.post('/criar-conta', data={
            'cpf': preregistered_user.cpf, 'email': identity['email'],
            'full_name': identity['full_name'], 'password': PASSWORD,
            'confirm_password': PASSWORD, 'is_cvs_member': 'false',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert 'sucesso' in response.get_data(as_text=True)
        db.session.expire_all()
        user = User.query.filter_by(cpf=preregistered_user.cpf).one()
        assert user.id == identifier
        assert user.check_password(PASSWORD)
        assert User.query.count() == 1

    def test_eligible_cpf_cannot_claim_an_existing_email(self, client, sample_cvs_member, sample_user):
        sample_cvs_member.cpf = '987.654.321-00'
        db.session.commit()
        identity = validate(client, '/verificar-cpf', cpf=sample_cvs_member.cpf)
        assert identity['valid'] is True
        assert validate(client, '/verificar-senha', password=PASSWORD)['valid'] is True
        assert validate(client, '/verificar-email', email=sample_user.email)['valid'] is False
        response = client.post('/criar-conta', data={
            'cpf': sample_cvs_member.cpf, 'email': sample_user.email,
            'full_name': identity['full_name'], 'password': PASSWORD,
            'confirm_password': PASSWORD, 'is_cvs_member': 'true',
        }, follow_redirects=True)
        assert response.status_code == 200
        assert 'já existe' in response.get_data(as_text=True)
        assert User.query.count() == 1
        assert User.query.filter_by(cpf=sample_cvs_member.cpf).first() is None
        db.session.expire_all()
        assert sample_user.check_password('TestPassword123!')
