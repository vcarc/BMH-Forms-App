"""Registration validation responses and their connection to final submission."""

from unittest.mock import patch
from uuid import uuid4

import pytest

from app.extensions import db
from app.models import CVSMember, User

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
        response = client.post('/criar-conta', data={'terms': 'on',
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
        response = client.post('/criar-conta', data={'terms': 'on',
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
        response = client.post('/criar-conta', data={'terms': 'on',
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


class TestNameValidationEndpoint:
    def test_accepted_names(self, client):
        for name in ['Maria da Silva', 'João Dávila-Souza', 'Ana Jr.']:
            assert validate(client, '/verificar-nome', full_name=name) == {'valid': True, 'message': ''}

    def test_refused_names_carry_the_message_of_the_final_submission(self, client):
        for fields, message in [
            ({'full_name': 'Maria 2'}, 'Nome contém caracteres inválidos.'),
            ({'full_name': 'Maria <b>'}, 'Nome contém caracteres inválidos.'),
            ({'full_name': 'M'}, 'Nome deve ter pelo menos 2 caracteres.'),
            ({'full_name': ''}, 'Nome completo é obrigatório.'),
            ({'invalid_field': 'synthetic'}, 'Nome completo é obrigatório.'),
        ]:
            data = validate(client, '/verificar-nome', **fields)
            assert data == {'valid': False, 'message': message}, fields

    def test_endpoint_has_the_csrf_protection_of_the_other_validation_endpoints(self, app, monkeypatch):
        monkeypatch.setitem(app.config, 'WTF_CSRF_ENABLED', True)
        response = app.test_client().post('/verificar-nome', data={'full_name': 'Maria'})
        assert response.status_code == 400


class TestRegistrationForm:
    """The form has no native validation: the page carries the messages, the server enforces every rule."""

    FIELDS = {
        'cpf': '123.456.789-09', 'full_name': 'Maria da Silva', 'email': 'maria@example.com',
        'password': PASSWORD, 'confirm_password': PASSWORD, 'terms': 'on', 'recaptcha_token': 'token-never-returned',
    }

    def submit(self, client, **changes):
        data = {**self.FIELDS, **changes}
        return client.post('/criar-conta', data={key: value for key, value in data.items() if value is not None})

    def test_form_has_no_native_validation(self, client):
        page = client.get('/criar-conta').get_data(as_text=True)
        assert '<form id="registration-form"' in page and 'novalidate' in page
        assert 'data-error-field' not in page

    @pytest.mark.parametrize('terms', [None, ''])
    def test_unchecked_terms_are_rejected_by_the_server(self, client, sample_cvs_member, terms):
        response = self.submit(client, cpf=sample_cvs_member.cpf, terms=terms)
        page = response.get_data(as_text=True)
        assert response.status_code == 200
        assert 'É necessário aceitar os Termos de Uso e a Política de Privacidade.' in page
        assert 'data-error-field="terms"' in page
        assert User.query.count() == 0

    @pytest.mark.parametrize('changes, field, message', [
        ({'full_name': 'Maria 2'}, 'full_name', 'Nome contém caracteres inválidos.'),
        ({'full_name': ''}, 'full_name', 'Nome completo é obrigatório.'),
        ({'email': 'invalid'}, 'email', None),
        ({'password': 'weak', 'confirm_password': 'weak'}, 'password', None),
        ({'confirm_password': PASSWORD + 'x'}, 'confirm_password', None),
        ({'cpf': '000.000.000-00'}, 'cpf', None),
    ])
    def test_rejected_submission_reopens_the_step_of_the_field_and_keeps_the_permitted_values(
            self, client, changes, field, message):
        response = self.submit(client, **changes)
        page = response.get_data(as_text=True)
        assert response.status_code == 200
        assert f'data-error-field="{field}"' in page
        if message:
            assert message in page
        # The mismatch message is part of the page and only unhidden for this field
        assert ('id="password-match" class="mt-1 text-sm text-red-500"' in page) == (field == 'confirm_password')
        sent = {**self.FIELDS, **changes}
        for name, key in [('cpf', 'cpf'), ('full_name', 'full_name'), ('email', 'email')]:
            assert f'value="{sent[key]}"' in page
        assert PASSWORD not in page and 'token-never-returned' not in page
        assert User.query.count() == 0

    def test_kept_values_are_escaped(self, client):
        response = self.submit(client, full_name='Maria 2 <script>alert("x")</script>\'', email='a"><b>@example.com')
        page = response.get_data(as_text=True)
        assert '<script>alert' not in page and '<b>@example.com' not in page
        assert 'value="Maria 2 &lt;script&gt;alert(&#34;x&#34;)&lt;/script&gt;&#39;"' in page

    def test_kept_values_are_limited_in_length(self, client):
        page = self.submit(client, full_name='A1' * 500).get_data(as_text=True)
        assert 'A1' * 75 in page and 'A1' * 76 not in page

    def test_error_without_a_field_is_flashed_and_still_keeps_the_values(self, client, monkeypatch):
        from app.services.auth_service import AuthService
        monkeypatch.setattr(AuthService, 'register_user', lambda *args, **kwargs: {
            'success': False, 'user': None, 'validation_errors': {},
            'error_message': 'Erro ao criar conta. Por favor, tente novamente.'})
        page = self.submit(client).get_data(as_text=True)
        assert 'Erro ao criar conta. Por favor, tente novamente.' in page
        assert 'data-error-field="form"' in page and 'value="Maria da Silva"' in page

    def test_complete_registration_still_succeeds(self, client, sample_cvs_member):
        email = f'complete-{uuid4().hex}@example.com'
        response = self.submit(client, cpf=sample_cvs_member.cpf, full_name=sample_cvs_member.full_name,
                               email=email, is_cvs_member='true')
        assert response.status_code == 302 and response.headers['Location'].endswith('/login')
        assert User.query.filter_by(email=email).one().check_password(PASSWORD)


class TestNamesWithApostropheAndAccents:
    NAMES = ["D'Ávila", 'D’Ávila', 'João Gonçalves', 'Antônio de Sá', 'Müller', 'Ana-Maria', 'Ana Jr.']

    @pytest.mark.parametrize('name', NAMES)
    def test_name_endpoint_accepts_the_names(self, client, name):
        assert validate(client, '/verificar-nome', full_name=name) == {'valid': True, 'message': ''}

    @pytest.mark.parametrize('name', ['João×Silva', 'Maria & Silva', '<b>Maria</b>', 'Maria "Mara"'])
    def test_name_endpoint_refuses_symbols_and_markup(self, client, name):
        assert validate(client, '/verificar-nome', full_name=name)['valid'] is False

    @pytest.mark.parametrize('name', NAMES)
    def test_registration_stores_the_name_as_typed(self, client, preregistered_user, name):
        response = client.post('/criar-conta', data={
            'terms': 'on', 'cpf': preregistered_user.cpf, 'email': preregistered_user.email, 'full_name': name,
            'password': PASSWORD, 'confirm_password': PASSWORD})
        assert response.status_code == 302
        db.session.expire_all()
        stored = User.query.filter_by(cpf=preregistered_user.cpf).one().full_name
        assert stored == name or stored == name.title().replace('Jr.', 'Jr.')
        assert '&' not in stored

    def test_registered_data_returned_for_the_cpf_keeps_apostrophes_as_text(self, client, sample_cvs_member):
        sample_cvs_member.full_name = "Joana D'Ávila"
        db.session.commit()
        assert validate(client, '/verificar-cpf', cpf=sample_cvs_member.cpf)['full_name'] == "Joana D'Ávila"

    def test_a_rejected_name_is_shown_again_escaped_and_not_double_escaped(self, client):
        response = client.post('/criar-conta', data={
            'terms': 'on', 'cpf': '123.456.789-09', 'email': 'a@example.com', 'full_name': 'D\'Ávila 2 <i>',
            'password': PASSWORD, 'confirm_password': PASSWORD})
        page = response.get_data(as_text=True)
        assert 'value="D&#39;Ávila 2 &lt;i&gt;"' in page
        assert '&amp;#' not in page


@pytest.mark.parametrize('has_account_row', [False, True], ids=['imported-member', 'imported-member-who-got-the-link'])
def test_a_member_imported_with_the_digits_alone_can_register(client, app_context, has_account_row):
    """Imports used to save the CPF without its dots and dash."""
    db.session.add(CVSMember(cpf='52998224725', full_name='Synthetic Member', id_dav='DAV-1'))
    if has_account_row:
        db.session.add(User(cpf='52998224725', full_name='Synthetic Member', email='old@example.test', is_preregistered=True))
    db.session.commit()
    assert validate(client, '/verificar-cpf', cpf='529.982.247-25')['valid'] is True
    with patch('app.services.auth_service.send_confirmation_email'):
        response = client.post('/criar-conta', data={
            'cpf': '529.982.247-25', 'email': 'chosen@example.test', 'full_name': 'Synthetic Member',
            'password': PASSWORD, 'confirm_password': PASSWORD, 'terms': 'on'})
    assert response.location == '/login'
    user, member = User.query.one(), CVSMember.query.one()
    assert (user.email, user.cpf, member.cpf, user.is_cvs_member) == ('chosen@example.test', '529.982.247-25', '529.982.247-25', True)
    assert validate(client, '/verificar-cpf', cpf='52998224725')['user_exists'] is True
