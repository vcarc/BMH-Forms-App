"""
Test complete auth flows - registration, login, password recovery
Tests the actual user journeys that matter for your app
"""

from unittest.mock import patch
from datetime import datetime
import pytest

from app.models import User
from app.extensions import db
from werkzeug.security import check_password_hash


class TestRegistrationFlow:
    """Test user registration from start to finish"""


    def test_registration_with_invalid_cpf(self, client):
        """Test registration fails with invalid CPF"""
        response = client.post('/criar-conta', data={'terms': 'on',
            'cpf': '000.000.000-00',
            'email': 'test@example.com',
            'full_name': 'Test User',
            'password': 'StrongPassword123!',
            'confirm_password': 'StrongPassword123!'
        }, follow_redirects=True)

        # Should show error and not create user
        user = User.query.filter_by(email='test@example.com').first()
        assert user is None


    def test_registration_with_password_mismatch(self, client, sample_cvs_member):
        """Test registration fails with password mismatch"""
        response = client.post('/criar-conta', data={'terms': 'on',
            'cpf': '123.456.789-01',
            'email': 'mismatch@example.com',
            'full_name': 'Synthetic Member',
            'password': 'StrongPassword123!',
            'confirm_password': 'DifferentPassword123!',
            'is_cvs_member': 'true'
        }, follow_redirects=True)

        # Should show password mismatch error
        assert 'coincidem' in response.get_data(as_text=True)

        # User should not be created
        user = User.query.filter_by(email='mismatch@example.com').first()
        assert user is None

    def test_registration_with_weak_password(self, client, sample_cvs_member):
        """Test registration fails with weak password"""
        response = client.post('/criar-conta', data={'terms': 'on',
            'cpf': '123.456.789-01',
            'email': 'weak@example.com',
            'full_name': 'Synthetic Member',
            'password': '123',  # Weak password
            'confirm_password': '123',
            'is_cvs_member': 'true'
        }, follow_redirects=True)

        # Should show password strength error
        assert 'senha' in response.get_data(as_text=True).lower()

        # User should not be created
        user = User.query.filter_by(email='weak@example.com').first()
        assert user is None

    def test_registration_with_invalid_email(self, client, sample_cvs_member):
        """Test registration fails with invalid email format"""
        response = client.post('/criar-conta', data={'terms': 'on',
            'cpf': '123.456.789-01',
            'email': 'invalid-email',
            'full_name': 'Synthetic Member',
            'password': 'StrongPassword123!',
            'confirm_password': 'StrongPassword123!',
            'is_cvs_member': 'true'
        }, follow_redirects=True)

        # Should show error for invalid email
        assert 'inválido' in response.get_data(as_text=True) or 'válido' in response.get_data(as_text=True)
        assert User.query.filter_by(email='invalid-email').first() is None

    def test_registration_non_cvs_member_blocked(self, client):
        """Test that non-CVS members cannot register"""
        response = client.post('/criar-conta', data={'terms': 'on',
            'cpf': '999.888.777-66',  # Not in CVS database
            'email': 'notmember@example.com',
            'full_name': 'Not A Member',
            'password': 'StrongPassword123!',
            'confirm_password': 'StrongPassword123!',
            'is_cvs_member': 'false'
        }, follow_redirects=True)

        # Should show error about CPF not found
        assert 'não encontrado' in response.get_data(as_text=True)

        # User should not be created
        user = User.query.filter_by(email='notmember@example.com').first()
        assert user is None


class TestLoginFlow:
    """Test user login flow"""

    def test_successful_login(self, client, confirmed_user):
        """Test successful login flow"""
        # Step 1: Visit login page
        response = client.get('/login')
        assert response.status_code == 200

        # Step 2: Submit valid credentials
        response = client.post('/login', data={
            'email': 'confirmed@example.com',
            'password': 'ConfirmedPass123!'
        }, follow_redirects=True)

        # Step 3: Should redirect to home and create session
        assert response.status_code == 200

        with client.session_transaction() as session:
            assert session['user_id'] == confirmed_user.id
        # Check access to a protected route
        response = client.get('/dashboard/')
        assert response.status_code == 200  # Should not redirect to login

    def test_login_with_wrong_password(self, client, confirmed_user):
        """Test login fails with wrong password"""
        response = client.post('/login', data={
            'email': 'confirmed@example.com',
            'password': 'WrongPassword!'
        }, follow_redirects=True)

        # Should show error message
        assert 'inválidos' in response.get_data(as_text=True)
        with client.session_transaction() as session:
            assert 'user_id' not in session

    def test_login_rate_limiting(self, client, confirmed_user):
        from app.services.auth_helpers import get_login_attempts_db

        for attempt in range(1, 6):
            response = client.post('/login', data={
                'email': confirmed_user.email, 'password': 'WrongPassword123!'
            })
            state = get_login_attempts_db(confirmed_user.email)
            assert state['attempts_count'] == attempt
            assert state['is_in_cooldown'] is (attempt == 5)
        assert 'Aguarde' in response.get_data(as_text=True)
        with client.session_transaction() as session:
            assert 'user_id' not in session

    def test_login_unconfirmed_user(self, client, unconfirmed_user):
        """Test login fails for unconfirmed user with proper messaging"""
        response = client.post('/login', data={
            'email': 'unconfirmed@example.com',
            'password': 'UnconfirmedPass123!'
        }, follow_redirects=True)

        # Should show confirmation required message with resend option
        response_text = response.get_data(as_text=True)
        assert 'confirmada' in response_text or 'confirmar' in response_text
        assert 'reenviar' in response_text or 'reenviar' in response_text.lower()

        # Should not create a session
        with client.session_transaction() as session:
            assert 'user_email' not in session
            assert 'user_id' not in session

    def test_login_unconfirmed_user_with_wrong_password(self, client, unconfirmed_user):
        """Test login with wrong password for unconfirmed user"""
        response = client.post('/login', data={
            'email': 'unconfirmed@example.com',
            'password': 'WrongPassword123!'
        }, follow_redirects=True)

        # Should show password error, not confirmation error
        response_text = response.get_data(as_text=True)
        assert 'inválidos' in response_text or 'senha' in response_text.lower()
        assert 'confirmada' not in response_text  # Should not mention confirmation


class TestPasswordRecoveryFlow:
    """Test password recovery flow"""

    @patch('app.services.auth_helpers.send_email', return_value=True)
    @patch('app.services.auth_helpers.is_email_configured', return_value=True)
    def test_recovery_response_does_not_reveal_account_existence(self, mock_configured, mock_send, client, confirmed_user):
        for email in (confirmed_user.email, 'nonexistent@example.com'):
            response = client.post('/esqueci-senha', data={'email': email})
            assert response.status_code == 200
            assert 'Se um usuário com este email existir, um link de redefinição será enviado.' in response.get_data(as_text=True)
            with client.session_transaction() as session:
                assert 'user_id' not in session
        mock_send.assert_called_once()


class TestPasswordResetFlow:
    """Test password reset flow - setting new password with token"""


    def test_reset_password_with_expired_token(self, client, confirmed_user):
        """Test password reset with expired token"""
        from app.models import PasswordResetToken
        from datetime import datetime, timedelta
        from werkzeug.security import generate_password_hash

        # Create an expired token with proper hash
        expired_token_hash = generate_password_hash('expired-token-123')
        expired_token = PasswordResetToken(
            user_id=confirmed_user.id,
            token_hash=expired_token_hash,
            expires_at=datetime.utcnow() - timedelta(hours=1)
        )
        db.session.add(expired_token)
        db.session.commit()

        # Try to access reset page with expired token
        response = client.get('/reset-password/expired-token-123')
        # Should redirect to login or show error
        assert response.status_code == 302
        assert response.location == '/login'

        # Try to submit new password with expired token
        response = client.post('/reset-password/expired-token-123', data={
            'password': 'NewPassword123!',
            'confirm_password': 'NewPassword123!'
        }, follow_redirects=True)

        # Should show error message or redirect to login
        assert 'Token inválido ou expirado.' in response.get_data(as_text=True)
        db.session.refresh(expired_token)
        assert expired_token.is_used is False
        db.session.refresh(confirmed_user)
        assert confirmed_user.check_password('ConfirmedPass123!')
        with client.session_transaction() as session:
            assert 'user_id' not in session

    def test_reset_password_with_invalid_token(self, client):
        """Test password reset with invalid/non-existent token"""
        # Try to access reset page with invalid token
        response = client.get('/reset-password/invalid-token-123')
        # Should redirect to login or show error
        assert response.status_code == 302
        assert response.location == '/login'

        # Try to submit new password with invalid token
        response = client.post('/reset-password/invalid-token-123', data={
            'password': 'NewPassword123!',
            'confirm_password': 'NewPassword123!'
        }, follow_redirects=True)

        # Should show error message or redirect to login
        assert 'Token inválido ou expirado.' in response.get_data(as_text=True)

    def test_reset_password_with_weak_password(self, client, confirmed_user):
        """Test password reset with weak password"""
        from app.services.auth_helpers import generate_reset_token

        # Generate a valid reset token
        token = generate_reset_token(confirmed_user)

        # Submit weak password
        response = client.post(f'/reset-password/{token}', data={
            'password': 'weak',
            'confirm_password': 'weak'
        }, follow_redirects=True)

        assert 'A senha deve ter pelo menos 8 caracteres.' in response.get_data(as_text=True)

        db.session.refresh(confirmed_user)
        assert confirmed_user.check_password('ConfirmedPass123!')
        with client.session_transaction() as session:
            assert 'user_id' not in session

    def test_reset_password_requires_matching_confirmation(self, client, confirmed_user):
        from app.services.auth_helpers import generate_reset_token, validate_reset_token

        original_hash = confirmed_user.password_hash
        token = generate_reset_token(confirmed_user)
        for confirmation in ('DifferentPassword123!', None):
            data = {'password': 'StrongPassword123!'}
            if confirmation is not None:
                data['confirm_password'] = confirmation
            response = client.post(f'/reset-password/{token}', data=data)
            assert response.status_code == 200
            assert 'As senhas não coincidem.' in response.get_data(as_text=True)
            db.session.refresh(confirmed_user)
            assert confirmed_user.password_hash == original_hash
            assert validate_reset_token(token)[0] is True


    def test_reset_password_with_empty_fields(self, client, confirmed_user):
        """Test password reset with empty password fields"""
        from app.services.auth_helpers import generate_reset_token

        # Generate a valid reset token
        token = generate_reset_token(confirmed_user)

        # Submit empty passwords
        response = client.post(f'/reset-password/{token}', data={
            'password': '',
            'confirm_password': ''
        }, follow_redirects=True)

        # Should show validation error
        assert 'Senha é obrigatória.' in response.get_data(as_text=True)
        db.session.refresh(confirmed_user)
        assert confirmed_user.check_password('ConfirmedPass123!')
        with client.session_transaction() as session:
            assert 'user_id' not in session


class TestEndToEndAuthFlows:
    """Test complete end-to-end authentication flows"""

    @patch('app.services.auth_helpers.send_email', return_value=True)
    @patch('app.services.auth_helpers.is_email_configured', return_value=True)
    def test_complete_password_reset_journey(self, mock_is_configured, mock_send_email, client, confirmed_user):
        import re
        from app.models import PasswordResetToken

        assert client.get('/esqueci-senha').status_code == 200
        response = client.post('/esqueci-senha', data={'email': confirmed_user.email})
        assert response.status_code == 200
        assert b'link de redefini' in response.data
        mock_send_email.assert_called_once()
        mail = mock_send_email.call_args.kwargs
        assert mail['recipients'] == [confirmed_user.email]
        assert 'senha' in mail['subject'].lower()
        match = re.search(r'/reset-password/([a-zA-Z0-9_-]+)', mail['html_body'])
        assert match is not None
        token = match.group(1)
        response = client.get(f'/reset-password/{token}')
        assert response.status_code == 200
        assert b'name="password"' in response.data
        assert b'name="confirm_password"' in response.data

        response = client.post(f'/reset-password/{token}', data={
            'password': 'NewSecurePassword123!', 'confirm_password': 'NewSecurePassword123!'
        })
        assert response.status_code == 302
        assert response.location == '/login'
        db.session.refresh(confirmed_user)
        new_hash = confirmed_user.password_hash
        assert check_password_hash(new_hash, 'NewSecurePassword123!')
        assert PasswordResetToken.query.filter_by(user_id=confirmed_user.id, is_used=False).count() == 0

        response = client.post(f'/reset-password/{token}', data={
            'password': 'AnotherPassword123!', 'confirm_password': 'AnotherPassword123!'
        })
        assert 'Token inválido ou expirado.' in response.get_data(as_text=True)
        db.session.refresh(confirmed_user)
        assert confirmed_user.password_hash == new_hash

        response = client.post('/login', data={
            'email': confirmed_user.email, 'password': 'NewSecurePassword123!'
        })
        assert response.status_code == 302
        with client.session_transaction() as session:
            assert session['user_id'] == confirmed_user.id
        assert client.get('/dashboard/').status_code == 200
        client.get('/logout')
        response = client.post('/login', data={
            'email': confirmed_user.email, 'password': 'ConfirmedPass123!'
        })
        assert 'inválidos' in response.get_data(as_text=True)
        with client.session_transaction() as session:
            assert 'user_id' not in session


class TestSessionIdentifierAtLogin:
    """Signing in replaces the session identifier: one learned before login (fixation) or after (replay) opens nothing."""

    DOMAIN = 'localhost.localdomain'

    def cookie(self, client):
        return client.get_cookie('session', domain=self.DOMAIN).value

    def replayed(self, app, value):
        other = app.test_client()
        other.set_cookie('session', value, domain=self.DOMAIN)
        return other

    def sign_in(self, client, email, password):
        client.get('/login')
        before = self.cookie(client)
        response = client.post('/login', data={'email': email, 'password': password})
        assert response.status_code == 302 and response.location.endswith('/')
        return before, self.cookie(client)

    def test_login_issues_a_new_session_identifier_and_the_one_from_before_is_useless(self, app, client, confirmed_user):
        before, after = self.sign_in(client, 'confirmed@example.com', 'ConfirmedPass123!')
        assert before and after and before != after
        assert client.get('/dashboard/').status_code == 200            # the new identifier is the signed-in session
        stale = self.replayed(app, before)
        assert stale.get('/dashboard/').status_code == 302              # fixation: the identifier known before login
        with stale.session_transaction() as session:
            assert 'user_id' not in session and 'user_email' not in session

    def test_an_administrator_login_is_rotated_too_and_admin_pages_reject_the_old_identifier(self, app, client, admin_user):
        before, after = self.sign_in(client, 'admin@example.com', 'AdminPass123!')
        assert before != after
        assert client.get('/admin/database-manager').status_code == 200
        stale = self.replayed(app, before)
        assert stale.get('/admin/database-manager').status_code in (302, 401, 403)
        with stale.session_transaction() as session:
            assert 'user_id' not in session and not session.get('is_admin')

    def test_the_session_keeps_working_after_rotation(self, client, confirmed_user):
        """Data collected before login (the CSRF token) survives, so forms opened before signing in still submit."""
        client.get('/login')
        with client.session_transaction() as session:
            session['verified_shares'] = {'share-before-login': '2999-01-01T00:00:00'}
        self.sign_in(client, 'confirmed@example.com', 'ConfirmedPass123!')
        with client.session_transaction() as session:
            assert session['user_id'] == confirmed_user.id
            assert session['verified_shares'] == {'share-before-login': '2999-01-01T00:00:00'}
        assert client.get('/dashboard/').status_code == 200

    def test_an_unconfirmed_account_with_the_right_password_is_not_signed_in_or_rotated(self, client, unconfirmed_user):
        client.get('/login')
        before = self.cookie(client)
        client.post('/login', data={'email': 'unconfirmed@example.com', 'password': 'UnconfirmedPass123!'})
        with client.session_transaction() as session:
            assert 'user_id' not in session and 'user_email' not in session
        assert self.cookie(client) == before

    def test_a_failed_login_changes_nothing_and_the_blocked_state_survives(self, client, confirmed_user):
        client.get('/login')
        before = self.cookie(client)
        response = client.post('/login', data={'email': 'confirmed@example.com', 'password': 'wrong-Password-1!'})
        assert response.status_code == 200
        with client.session_transaction() as session:
            assert 'user_id' not in session
        assert self.cookie(client) == before


class TestLogoutFlow:
    """Test user logout"""

    def test_logout(self, authenticated_client):
        """Test user can logout successfully"""
        # Step 1: Verify user is logged in
        response = authenticated_client.get('/dashboard/')
        assert response.status_code == 200

        # Step 2: Logout
        response = authenticated_client.get('/logout', follow_redirects=True)

        # Step 3: Should be redirected to login and session cleared
        assert response.status_code == 200

        # Step 4: Verify session is cleared by trying to access protected route
        response = authenticated_client.get('/dashboard/')
        assert response.status_code == 302
        with authenticated_client.session_transaction() as session:
            assert 'user_id' not in session
            assert 'user_email' not in session


class TestAccountVerification:
    """Test email verification flow"""

    @patch('app.services.auth_helpers.send_email', return_value=True)
    @patch('app.services.auth_helpers.is_email_configured', return_value=True)
    def test_resend_confirmation(self, mock_is_configured, mock_send_email, client, unconfirmed_user):
        from app.models import EmailVerificationToken

        response = client.post('/reenviar-confirmacao', data={
            'email': unconfirmed_user.email
        }, follow_redirects=True)
        assert 'Um novo e-mail de confirmação foi enviado.' in response.get_data(as_text=True)
        mock_send_email.assert_called_once()
        mail = mock_send_email.call_args.kwargs
        assert mail['recipients'] == [unconfirmed_user.email]
        token = EmailVerificationToken.query.filter_by(user_id=unconfirmed_user.id, is_used=False).one()
        assert token.token in mail['html_body']
        assert unconfirmed_user.is_confirmed is False

    def test_resend_confirmation_without_email(self, client):
        """Test resend confirmation without providing email"""
        response = client.post('/reenviar-confirmacao', data={}, follow_redirects=True)

        # Should show error message
        assert 'Por favor, faça login primeiro.' in response.get_data(as_text=True)

    def test_resend_confirmation_for_confirmed_user(self, client, confirmed_user):
        """Test resend confirmation for already confirmed user"""
        response = client.post('/reenviar-confirmacao', data={
            'email': 'confirmed@example.com'
        }, follow_redirects=True)

        # Should show that email is already confirmed
        assert 'confirmado' in response.get_data(as_text=True).lower()


class TestEmailConfirmationFlow:
    """Test complete email confirmation flow"""

    @patch('app.services.auth_helpers.send_email')
    @patch('app.services.auth_helpers.is_email_configured')
    def test_registration_sends_confirmation_email(self, mock_is_configured, mock_send_email, client, sample_cvs_member):
        """Test that registration automatically sends confirmation email"""
        # Mock email configuration
        mock_is_configured.return_value = True
        mock_send_email.return_value = True

        # Register a new user
        response = client.post('/criar-conta', data={'terms': 'on',
            'cpf': '123.456.789-01',
            'email': 'newuser@example.com',
            'full_name': 'Synthetic Member',
            'password': 'StrongPassword123!',
            'confirm_password': 'StrongPassword123!',
            'is_cvs_member': 'true',
            'id_dav': 'DAV001'
        }, follow_redirects=True)

        # Verify user was created but not confirmed
        from app.models import User
        user = User.query.filter_by(email='newuser@example.com').first()
        assert user is not None
        assert user.is_confirmed == False

        # Verify confirmation email was sent
        mock_send_email.assert_called_once()
        call_args = mock_send_email.call_args
        assert 'newuser@example.com' in call_args[1]['recipients']
        assert 'confirme' in call_args[1]['subject'].lower()
        assert response.status_code == 200
        assert user.cpf == sample_cvs_member.cpf
        assert check_password_hash(user.password_hash, 'StrongPassword123!')
        assert user.is_admin is False
        from app.models import EmailVerificationToken
        token = EmailVerificationToken.query.filter_by(user_id=user.id, is_used=False).one()
        assert token.expires_at > datetime.utcnow()
        assert f'/confirmar-email/{token.token}' in call_args.kwargs['html_body']


    def test_email_confirmation_flow_complete(self, client, unconfirmed_user):
        """Test complete email confirmation flow"""
        from app.services.auth_helpers import generate_email_verification_token

        # Step 1: Verify unconfirmed user cannot login
        response = client.post('/login', data={
            'email': 'unconfirmed@example.com',
            'password': 'UnconfirmedPass123!'
        }, follow_redirects=True)

        # Should show confirmation required message
        response_text = response.get_data(as_text=True)
        assert 'confirmada' in response_text or 'confirmar' in response_text
        assert 'reenviar' in response_text

        # Step 2: Generate confirmation token
        token = generate_email_verification_token(unconfirmed_user)
        assert token is not None

        # Step 3: Test confirmation with valid token
        response = client.get(f'/confirmar-email/{token}', follow_redirects=True)

        # Should show success message and redirect to login
        assert 'sucesso' in response.get_data(as_text=True).lower()
        assert response.status_code == 200

        # Step 4: Verify user is now confirmed
        unconfirmed_user = User.query.filter_by(email='unconfirmed@example.com').first()
        assert unconfirmed_user.is_confirmed == True

        # Step 5: Test that user can now login
        response = client.post('/login', data={
            'email': 'unconfirmed@example.com',
            'password': 'UnconfirmedPass123!'
        }, follow_redirects=True)

        # Should successfully login and redirect to home
        assert response.status_code == 200
        assert 'home' in response.request.url or 'dashboard' in response.request.url

    def test_email_confirmation_token_expiration(self, client, unconfirmed_user):
        """Test that expired tokens are rejected"""
        from app.models import EmailVerificationToken
        from datetime import datetime, timedelta

        # Create an expired token manually
        expired_token = EmailVerificationToken(
            user_id=unconfirmed_user.id,
            token='expired-token-123',
            expires_at=datetime.utcnow() - timedelta(hours=25)  # Expired 25 hours ago
        )
        db.session.add(expired_token)
        db.session.commit()

        # Test that expired token is rejected
        response = client.get('/confirmar-email/expired-token-123', follow_redirects=True)

        # Should show error message
        assert 'inválido' in response.get_data(as_text=True).lower() or 'expirado' in response.get_data(as_text=True).lower()

        # Verify user remains unconfirmed
        unconfirmed_user = User.query.filter_by(email='unconfirmed@example.com').first()
        assert unconfirmed_user.is_confirmed == False

    def test_email_confirmation_token_security(self, client, unconfirmed_user):
        """Test token security measures"""
        from app.services.auth_helpers import generate_email_verification_token

        # Test invalid token
        response = client.get('/confirmar-email/invalid-token-123', follow_redirects=True)
        assert 'inválido' in response.get_data(as_text=True).lower() or 'expirado' in response.get_data(as_text=True).lower()

        # Test already used token
        token = generate_email_verification_token(unconfirmed_user)

        # Use the token once
        response = client.get(f'/confirmar-email/{token}', follow_redirects=True)
        assert 'sucesso' in response.get_data(as_text=True).lower()

        # Try to use the same token again
        response = client.get(f'/confirmar-email/{token}', follow_redirects=True)
        assert 'inválido' in response.get_data(as_text=True).lower() or 'expirado' in response.get_data(as_text=True).lower()


class TestRegistrationEmailFlow:
    """Test registration email flow and edge cases"""


    @patch('app.services.auth_helpers.send_email')
    @patch('app.services.auth_helpers.is_email_configured')
    def test_registration_email_failure_handling(self, mock_is_configured, mock_send_email, client, sample_cvs_member):
        """Test handling when confirmation email fails to send"""
        # Mock email configuration
        mock_is_configured.return_value = True
        mock_send_email.return_value = False  # Email sending fails

        # Attempt registration
        response = client.post('/criar-conta', data={'terms': 'on',
            'cpf': '123.456.789-01',
            'email': 'emailfail@example.com',
            'full_name': 'Synthetic Member',
            'password': 'StrongPassword123!',
            'confirm_password': 'StrongPassword123!',
            'is_cvs_member': 'true',
            'id_dav': 'DAV001'
        }, follow_redirects=True)

        # Should still succeed (user created) but might show different message
        assert response.status_code == 200

        # Verify user was created
        from app.models import User
        user = User.query.filter_by(email='emailfail@example.com').first()
        assert user is not None
        assert user.is_confirmed == False
        mock_send_email.assert_called_once()
        with client.session_transaction() as session:
            assert 'user_id' not in session

    def test_registration_without_email_configuration(self, client, sample_cvs_member):
        """Test registration when email is not configured"""
        with patch('app.services.auth_helpers.is_email_configured') as mock_config, \
                patch('app.services.auth_helpers.send_email') as mock_send:
            mock_config.return_value = False

            response = client.post('/criar-conta', data={'terms': 'on',
                'cpf': '123.456.789-01',
                'email': 'noemail@example.com',
                'full_name': 'Synthetic Member',
                'password': 'StrongPassword123!',
                'confirm_password': 'StrongPassword123!',
                'is_cvs_member': 'true',
                'id_dav': 'DAV001'
            }, follow_redirects=True)

            # Should still succeed (user created)
            assert response.status_code == 200

            mock_send.assert_not_called()

        # Verify user was created
        from app.models import User
        user = User.query.filter_by(email='noemail@example.com').first()
        assert user is not None
        assert user.is_confirmed == False


class TestPasswordResetEmailFlow:
    """Test password reset email flow and content"""


    @patch('app.services.auth_helpers.send_email')
    @patch('app.services.auth_helpers.is_email_configured')
    def test_password_reset_email_failure_handling(self, mock_is_configured, mock_send_email, client, confirmed_user):
        """Test handling when password reset email fails to send"""
        # Mock email configuration
        mock_is_configured.return_value = True
        mock_send_email.return_value = False  # Email sending fails

        # Request password reset
        response = client.post('/esqueci-senha', data={
            'email': 'confirmed@example.com'
        }, follow_redirects=True)

        # Should still show success message for security (don't reveal if email failed)
        assert b'link de redefini' in response.data or b'enviado' in response.data

        mock_send_email.assert_called_once()
        db.session.refresh(confirmed_user)
        assert confirmed_user.check_password('ConfirmedPass123!')


@pytest.mark.parametrize('site,ends', [('cross-site', False), ('same-origin', True), ('none', True), (None, True)])
def test_only_another_site_cannot_end_the_login(authenticated_client, site, ends):
    response = authenticated_client.get('/logout', headers={'Sec-Fetch-Site': site} if site else {})
    assert response.location == ('/login' if ends else '/home/')
    with authenticated_client.session_transaction() as session:
        assert ('user_id' in session) is not ends
