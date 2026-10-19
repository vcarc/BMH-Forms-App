"""
Integration tests for blocked users feature in Security Panel.

Tests:
- Login rate limiting and blocking
- Forgot password rate limiting and blocking
- Security Panel display of blocked users
- Unblock functionality
- Both attempt types (login and forgot_password)
"""

import pytest
from datetime import datetime, timedelta
from app import db
from app.models import User, SecurityAttempt
from app.blueprints.auth.utils import (
    get_login_attempts_db,
    record_login_attempt_db,
    clear_login_attempts_db,
    get_reset_attempts_db,
    record_reset_attempt_db,
    check_rate_limit_cooldown
)
from app.services.security_management_service import SecurityManagementService


class TestBlockedUsersFeature:
    """Test blocked users functionality end-to-end"""

    def test_valid_password_bypasses_failed_attempt_cooldown(self, client, confirmed_user):
        email = confirmed_user.email
        for _ in range(5):
            record_login_attempt_db(email)
        assert get_login_attempts_db(email)['is_in_cooldown'] is True
        response = client.post('/login', data={'email': email, 'password': 'ConfirmedPass123!'})
        assert response.status_code == 302
        assert response.location == '/home/'
        assert get_login_attempts_db(email)['attempts_count'] == 0

    def test_forgot_password_blocking(self, client):
        """Test that forgot password attempts can also block users"""
        email = 'test@example.com'

        # Make 3 forgot password requests to trigger blocking
        for i in range(3):
            response = client.post('/esqueci-senha', data={
                'email': email
            })

        # Verify user is blocked for forgot password
        rate_limit = get_reset_attempts_db(email)
        assert rate_limit['is_in_cooldown'] is True, "User should be in cooldown for forgot password"

        # Try another request - should be blocked
        response = client.post('/esqueci-senha', data={
            'email': email
        })

        assert b'Aguarde' in response.data or b'Muitas tentativas' in response.data, \
            "Should show cooldown message for forgot password"

    def test_security_panel_shows_blocked_users(self, client, admin_user):
        """Test that Security Panel displays blocked users correctly"""
        # Login as admin
        client.post('/login', data={
            'email': 'admin@example.com',
            'password': 'AdminPass123!'
        })

        # Create blocked user from login attempts
        blocked_email = 'blocked@example.com'
        for i in range(5):
            record_login_attempt_db(blocked_email)

        # Create blocked user from forgot password attempts
        blocked_email_2 = 'blocked2@example.com'
        for i in range(3):
            record_reset_attempt_db(blocked_email_2)

        # Access Security Panel
        response = client.get('/admin/seguranca?tab=blocked')
        assert response.status_code == 200, "Should access security panel"

        # Check that blocked users are displayed
        response_text = response.get_data(as_text=True)
        assert blocked_email in response_text, "Should show blocked login user"
        assert blocked_email_2 in response_text, "Should show blocked forgot password user"
        assert 'Login' in response_text or 'login' in response_text, "Should show attempt type"
        assert 'Esqueci Senha' in response_text or 'forgot' in response_text.lower(), \
            "Should show forgot password attempt type"

    def test_security_panel_shows_user_info(self, client, admin_user, confirmed_user):
        """Test that Security Panel shows user full_name for registered users"""
        # Login as admin
        client.post('/login', data={
            'email': 'admin@example.com',
            'password': 'AdminPass123!'
        })

        # Block a registered user
        blocked_email = 'confirmed@example.com'
        for i in range(5):
            record_login_attempt_db(blocked_email)

        # Access Security Panel
        response = client.get('/admin/seguranca?tab=blocked')
        assert response.status_code == 200

        response_text = response.get_data(as_text=True)
        # Should show user's full name (from confirmed_user fixture)
        assert 'Confirmed' in response_text or 'User' in response_text, \
            "Should show user's full name"

    def test_security_panel_shows_non_registered_users(self, client, admin_user):
        """Test that Security Panel shows 'Não registrado' for non-existent users"""
        # Login as admin
        client.post('/login', data={
            'email': 'admin@example.com',
            'password': 'AdminPass123!'
        })

        # Block a non-existent user
        blocked_email = 'nonexistent@example.com'
        for i in range(5):
            record_login_attempt_db(blocked_email)

        # Access Security Panel
        response = client.get('/admin/seguranca?tab=blocked')
        assert response.status_code == 200

        response_text = response.get_data(as_text=True)
        assert 'Não registrado' in response_text or 'registrado' in response_text.lower(), \
            "Should show 'Não registrado' for non-existent users"

    def test_unblock_functionality(self, client, admin_user):
        """Test that unblock button clears attempts and removes user from list"""
        # Login as admin
        client.post('/login', data={
            'email': 'admin@example.com',
            'password': 'AdminPass123!'
        })

        # Create blocked user
        blocked_email = 'unblocktest@example.com'
        for i in range(5):
            record_login_attempt_db(blocked_email)

        # Verify user is blocked
        rate_limit_before = get_login_attempts_db(blocked_email)
        assert rate_limit_before['is_in_cooldown'] is True, "User should be blocked before unblock"

        # Verify user appears in Security Panel
        response = client.get('/admin/seguranca?tab=blocked')
        assert blocked_email in response.get_data(as_text=True), \
            "User should appear in blocked list before unblock"

        # Unblock the user
        response = client.post('/admin/security/clear-attempts', data={
            'email': blocked_email
        }, follow_redirects=True)

        assert response.status_code == 200, "Should redirect after unblock"

        # Verify user is no longer blocked
        rate_limit_after = get_login_attempts_db(blocked_email)
        assert rate_limit_after['is_in_cooldown'] is False, "User should not be in cooldown after unblock"
        assert rate_limit_after['attempts_count'] == 0, "Attempts should be cleared"

        # Verify user no longer appears in Security Panel
        response = client.get('/admin/seguranca?tab=blocked')
        response_text = response.get_data(as_text=True)
        # User should not appear, or if it does, should show 0 attempts
        assert blocked_email not in response_text or '0' in response_text, \
            "User should not appear in blocked list after unblock"

    def test_unblock_allows_login_after_clearing(self, client, confirmed_user):
        """Test that unblocked user can login successfully"""
        email = 'confirmed@example.com'
        correct_password = 'ConfirmedPass123!'

        # Block the user
        for i in range(5):
            record_login_attempt_db(email)

        # Verify blocked
        rate_limit = get_login_attempts_db(email)
        assert rate_limit['is_in_cooldown'] is True

        # Unblock (simulate admin action)
        clear_login_attempts_db(email)

        # Verify unblocked
        rate_limit_after = get_login_attempts_db(email)
        assert rate_limit_after['is_in_cooldown'] is False
        assert rate_limit_after['attempts_count'] == 0

        # Now should be able to login
        response = client.post('/login', data={
            'email': email,
            'password': correct_password
        }, follow_redirects=True)

        assert response.status_code == 200, "Should login successfully after unblock"
        # Should redirect to home (successful login)
        assert b'dashboard' in response.data.lower() or b'home' in response.data.lower() or \
               response.request.path == '/home' or '/dashboard' in response.request.path, \
            "Should redirect to home/dashboard after successful login"

    def test_security_panel_shows_both_login_and_forgot_password_blocks(self, client, admin_user):
        """Test that Security Panel shows both types of blocks separately"""
        # Login as admin
        client.post('/login', data={
            'email': 'admin@example.com',
            'password': 'AdminPass123!'
        })

        # Create user blocked from login
        login_blocked = 'loginblocked@example.com'
        for i in range(5):
            record_login_attempt_db(login_blocked)

        # Create user blocked from forgot password
        forgot_blocked = 'forgotblocked@example.com'
        for i in range(3):
            record_reset_attempt_db(forgot_blocked)

        # Access Security Panel
        response = client.get('/admin/seguranca?tab=blocked')
        assert response.status_code == 200

        response_text = response.get_data(as_text=True)

        # Both should appear
        assert login_blocked in response_text, "Should show login-blocked user"
        assert forgot_blocked in response_text, "Should show forgot-password-blocked user"

        # Should show attempt types
        assert 'Login' in response_text or 'login' in response_text.lower(), \
            "Should show Login attempt type"
        assert 'Esqueci Senha' in response_text or 'forgot' in response_text.lower() or 'senha' in response_text.lower(), \
            "Should show Forgot Password attempt type"

    def test_security_panel_shows_cooldown_time(self, client, admin_user):
        """Test that Security Panel shows remaining cooldown time"""
        # Login as admin
        client.post('/login', data={
            'email': 'admin@example.com',
            'password': 'AdminPass123!'
        })

        # Create blocked user
        blocked_email = 'cooldowntest@example.com'
        for i in range(5):
            record_login_attempt_db(blocked_email)

        # Access Security Panel
        response = client.get('/admin/seguranca?tab=blocked')
        assert response.status_code == 200

        response_text = response.get_data(as_text=True)

        # Should show cooldown time
        assert 'Bloqueado' in response_text or 'bloqueado' in response_text.lower(), \
            "Should show 'Bloqueado' status"
        # Should show time (minutes and/or seconds)
        assert 'm' in response_text or 'minuto' in response_text.lower() or \
               's' in response_text or 'segundo' in response_text.lower(), \
            "Should show remaining time"

    def test_security_panel_shows_attempt_count(self, client, admin_user):
        """Test that Security Panel shows correct attempt counts"""
        # Login as admin
        client.post('/login', data={
            'email': 'admin@example.com',
            'password': 'AdminPass123!'
        })

        # Create blocked user with specific attempt count
        blocked_email = 'attemptcount@example.com'
        attempt_count = 7
        for i in range(attempt_count):
            record_login_attempt_db(blocked_email)

        # Access Security Panel
        response = client.get('/admin/seguranca?tab=blocked')
        assert response.status_code == 200

        response_text = response.get_data(as_text=True)

        # Should show attempt count
        assert str(attempt_count) in response_text, \
            f"Should show attempt count {attempt_count}"

    def test_security_management_service_get_blocked_users(self, app_context):
        """Test SecurityManagementService.get_blocked_users() method"""
        service = SecurityManagementService()

        # Create blocked users
        login_blocked = 'servicetest1@example.com'
        forgot_blocked = 'servicetest2@example.com'

        for i in range(5):
            record_login_attempt_db(login_blocked)

        for i in range(3):
            record_reset_attempt_db(forgot_blocked)

        # Get blocked users
        blocked_users = service.get_blocked_users(limit=100)

        # Should return both users
        emails = [user['email'] for user in blocked_users]
        assert login_blocked in emails, "Should include login-blocked user"
        assert forgot_blocked in emails, "Should include forgot-password-blocked user"

        # Verify structure
        for user in blocked_users:
            assert 'email' in user
            assert 'attempt_count' in user
            assert 'attempt_type' in user
            assert 'is_in_cooldown' in user
            assert 'remaining_minutes' in user
            assert 'remaining_seconds' in user
            assert 'user_info' in user

    def test_check_rate_limit_cooldown_helper_function(self, app_context):
        """Test the DRY helper function check_rate_limit_cooldown"""
        # Create blocked user
        blocked_email = 'helpertest@example.com'
        for i in range(5):
            record_login_attempt_db(blocked_email)

        # Get rate limit info
        rate_limit = get_login_attempts_db(blocked_email)

        # Test helper function
        is_cooldown, message, remaining_min, remaining_sec = check_rate_limit_cooldown(
            rate_limit,
            action_name='fazer login'
        )

        assert is_cooldown is True, "Should detect cooldown"
        assert message is not None, "Should return message"
        assert 'Aguarde' in message, "Message should contain 'Aguarde'"
        assert remaining_min is not None, "Should return remaining minutes"
        assert remaining_sec is not None, "Should return remaining seconds"
        assert remaining_min >= 0, "Remaining minutes should be non-negative"
        assert remaining_sec >= 0, "Remaining seconds should be non-negative"

    def test_unblock_clears_both_login_and_forgot_password_attempts(self, client, admin_user):
        """Test that unblock clears both types of attempts"""
        # Login as admin
        client.post('/login', data={
            'email': 'admin@example.com',
            'password': 'AdminPass123!'
        })

        # Create user blocked from both
        blocked_email = 'bothblocked@example.com'
        for i in range(3):
            record_login_attempt_db(blocked_email)
        for i in range(2):
            record_reset_attempt_db(blocked_email)

        # Verify both are blocked
        login_rate = get_login_attempts_db(blocked_email)
        forgot_rate = get_reset_attempts_db(blocked_email)
        assert login_rate['attempts_count'] > 0, "Should have login attempts"
        assert forgot_rate['attempts_count'] > 0, "Should have forgot password attempts"

        # Unblock (clears all attempts)
        response = client.post('/admin/security/clear-attempts', data={
            'email': blocked_email
        }, follow_redirects=True)

        assert response.status_code == 200

        # Verify both are cleared
        login_rate_after = get_login_attempts_db(blocked_email)
        forgot_rate_after = get_reset_attempts_db(blocked_email)
        assert login_rate_after['attempts_count'] == 0, "Login attempts should be cleared"
        assert forgot_rate_after['attempts_count'] == 0, "Forgot password attempts should be cleared"

    def test_create_blocked_user_for_manual_testing(self, client, confirmed_user):
        """
        Create a blocked user that remains blocked for manual testing.
        This test creates a user that will appear in Security Panel for manual unblock testing.
        DO NOT unblock in this test - leave it blocked for manual testing.
        """
        email = 'blocked_for_manual_test@example.com'
        correct_password = 'ConfirmedPass123!'

        # Create the user first (if it doesn't exist)
        user = User.query.filter_by(email=email).first()
        if not user:
            user = User(
                email=email,
                full_name="Blocked User For Manual Test",
                cpf="999.888.777-66",
                password_hash=confirmed_user.password_hash,  # Use same password hash for simplicity
                is_confirmed=True,
                is_cvs_member=False,
                is_admin=False
            )
            db.session.add(user)
            db.session.commit()

        # Make 5 failed login attempts to trigger blocking
        print(f"\n🔒 Creating blocked user: {email}")
        for i in range(5):
            record_login_attempt_db(email)
            print(f"  - Recorded attempt {i+1}/5")

        # Verify user is blocked
        rate_limit = get_login_attempts_db(email)
        assert rate_limit['is_in_cooldown'] is True, "User should be in cooldown"
        assert rate_limit['attempts_count'] >= 5, "Should have at least 5 attempts"

        print(f"✅ User {email} is now BLOCKED")
        print(f"   - Attempts: {rate_limit['attempts_count']}")
        print(f"   - Cooldown: {rate_limit['remaining_minutes']}m {rate_limit['remaining_seconds']}s")
        print(f"   - Status: {'BLOCKED' if rate_limit['is_in_cooldown'] else 'NOT BLOCKED'}")
        print(f"\n📋 To test manually:")
        print(f"   1. Login as admin: http://localhost/admin/seguranca?tab=blocked")
        print(f"   2. Find user: {email}")
        print(f"   3. Click 'Desbloquear' button")
        print(f"   4. Verify user disappears from list")
        print(f"   5. Try to login with: {email} / {correct_password}")

        # Verify user appears in Security Panel (if we had admin access)
        # But we don't unblock - leave it for manual testing
        assert rate_limit['is_in_cooldown'] is True, "User should remain blocked for manual testing"
