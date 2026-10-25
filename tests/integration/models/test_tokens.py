"""
Token expiry, single-use persistence, cleanup and account isolation.
"""

import pytest
from datetime import datetime, timedelta, timezone
from sqlalchemy.exc import IntegrityError
from unittest.mock import patch
from app.models import EmailVerificationToken, PasswordResetToken, OTPCode, User, FormResult
from app.extensions import db


class TestEmailVerificationToken:
    """Test cases for EmailVerificationToken model."""

    def test_email_verification_token_required_fields(self, app_context, unconfirmed_user):
        """Test required field validation."""
        # Test missing user_id - this will fail at __init__ level
        with pytest.raises(TypeError):  # user_id is required in __init__
            token = EmailVerificationToken(
                token="test-token",
                expires_at=datetime.utcnow() + timedelta(hours=24)
            )

        # Test missing token - this will fail at __init__ level
        with pytest.raises(TypeError):  # token is required in __init__
            token = EmailVerificationToken(
                user_id=unconfirmed_user.id,
                expires_at=datetime.utcnow() + timedelta(hours=24)
            )

        # Test missing expires_at - this will fail at __init__ level
        with pytest.raises(TypeError):  # expires_at is required in __init__
            token = EmailVerificationToken(
                user_id=unconfirmed_user.id,
                token="test-token"
            )

    def test_email_verification_token_uniqueness(self, app_context, unconfirmed_user):
        """Test token uniqueness constraint."""
        expires_at = datetime.utcnow() + timedelta(hours=24)

        # Create first token
        token1 = EmailVerificationToken(
            user_id=unconfirmed_user.id,
            token="unique-token-123",
            expires_at=expires_at
        )
        db.session.add(token1)
        db.session.commit()

        # Try to create token with same token string
        token2 = EmailVerificationToken(
            user_id=unconfirmed_user.id,
            token="unique-token-123",  # Same token
            expires_at=expires_at
        )
        db.session.add(token2)

        with pytest.raises(IntegrityError):
            db.session.commit()

    def test_email_verification_token_is_valid(self, app_context, unconfirmed_user):
        """Test token validation logic."""
        # Use the same timezone-aware UTC clock as the application.
        with patch('app.services.time_service.TimeService.get_current_utc') as mock_get_current_utc:
            current_time = datetime(2026, 1, 15, 12, tzinfo=timezone.utc)
            mock_get_current_utc.return_value = current_time

            # Commit and reload against the application UTC clock.
            valid_expires_at = current_time + timedelta(hours=1)
            valid_token = EmailVerificationToken(
                user_id=unconfirmed_user.id,
                token="valid-token",
                expires_at=valid_expires_at
            )
            db.session.add(valid_token)
            db.session.commit()

            assert valid_token.is_valid() is True
            for current, expected in [
                (valid_expires_at - timedelta(microseconds=1), True),
                (valid_expires_at, False),
                (valid_expires_at + timedelta(microseconds=1), False),
            ]:
                mock_get_current_utc.return_value = current
                assert valid_token.is_valid() is expected
            mock_get_current_utc.return_value = current_time

            # Expired tokens must be rejected.
            expired_expires_at = current_time - timedelta(hours=1)
            expired_token = EmailVerificationToken(
                user_id=unconfirmed_user.id,
                token="expired-token",
                expires_at=expired_expires_at
            )
            db.session.add(expired_token)
            db.session.commit()

            assert expired_token.is_valid() == False

            # Test used token
            used_token = EmailVerificationToken(
                user_id=unconfirmed_user.id,
                token="used-token",
                expires_at=valid_expires_at
            )
            used_token.is_used = True  # Set after creation
            db.session.add(used_token)
            db.session.commit()

            assert used_token.is_valid() == False

    def test_email_verification_token_mark_as_used(self, app_context, unconfirmed_user):
        """Test marking token as used."""
        expires_at = datetime.utcnow() + timedelta(hours=24)
        token = EmailVerificationToken(
            user_id=unconfirmed_user.id,
            token="mark-used-token",
            expires_at=expires_at
        )

        db.session.add(token)
        db.session.commit()

        db.session.expire_all()
        assert token.user.id == unconfirmed_user.id
        assert token in unconfirmed_user.email_verification_tokens
        assert token.created_at is not None
        # Initially not used
        assert token.is_used == False
        assert token.used_at is None

        # Mark as used
        before_mark = datetime.utcnow()
        token.mark_as_used()
        after_mark = datetime.utcnow()

        # Verify token is marked as used
        assert token.is_used == True
        assert token.used_at is not None
        db.session.expire_all()
        assert before_mark <= token.used_at <= after_mark
        assert token.is_valid() is False

    def test_email_verification_token_cleanup_expired(self, app_context, unconfirmed_user):
        """Test cleanup of expired tokens."""
        # Create expired tokens
        expired_token1 = EmailVerificationToken(
            user_id=unconfirmed_user.id,
            token="expired-1",
            expires_at=datetime.utcnow() - timedelta(days=2)
        )

        expired_token2 = EmailVerificationToken(
            user_id=unconfirmed_user.id,
            token="expired-2",
            expires_at=datetime.utcnow() - timedelta(days=1)
        )

        # Create used token
        used_token = EmailVerificationToken(
            user_id=unconfirmed_user.id,
            token="used-token",
            expires_at=datetime.utcnow() + timedelta(hours=1)
        )
        used_token.is_used = True  # Set after creation

        # Create old token (older than 30 days)
        old_token = EmailVerificationToken(
            user_id=unconfirmed_user.id,
            token="old-token",
            expires_at=datetime.utcnow() + timedelta(hours=1)
        )
        old_token.created_at = datetime.utcnow() - timedelta(days=35)

        # Create valid token
        valid_token = EmailVerificationToken(
            user_id=unconfirmed_user.id,
            token="valid-token",
            expires_at=datetime.utcnow() + timedelta(hours=1)
        )

        db.session.add_all([expired_token1, expired_token2, used_token, old_token, valid_token])
        db.session.commit()

        # Cleanup expired tokens
        cleaned_count = EmailVerificationToken.cleanup_expired_tokens()

        # Should clean up expired, used, and old tokens
        assert cleaned_count == 4
        assert EmailVerificationToken.query.count() == 1

        # Valid token should still exist
        remaining_token = EmailVerificationToken.query.filter_by(token="valid-token").first()
        assert remaining_token is not None

    def test_email_verification_token_invalidate_user_tokens(self, app_context, unconfirmed_user):
        """Test invalidating all tokens for a user."""
        # Create multiple tokens for the same user
        token1 = EmailVerificationToken(
            user_id=unconfirmed_user.id,
            token="token-1",
            expires_at=datetime.utcnow() + timedelta(hours=1)
        )

        token2 = EmailVerificationToken(
            user_id=unconfirmed_user.id,
            token="token-2",
            expires_at=datetime.utcnow() + timedelta(hours=1)
        )

        db.session.add_all([token1, token2])
        db.session.commit()

        other = User(email='other-token-owner@example.test', cpf='11122233344', full_name='Synthetic owner')
        db.session.add(other)
        db.session.flush()
        foreign = EmailVerificationToken(user_id=other.id, token='foreign-token',
                                      expires_at=datetime.now(timezone.utc) + timedelta(hours=1))
        db.session.add(foreign)
        db.session.commit()

        # Invalidate all tokens for user
        invalidated_count = EmailVerificationToken.invalidate_user_tokens(unconfirmed_user.id)

        assert invalidated_count == 2

        # Verify tokens are marked as used
        assert token1.is_used == True
        assert token2.is_used == True
        db.session.expire_all()
        assert token1.is_used is True and token2.is_used is True
        assert foreign.is_used is False
        assert foreign.used_at is None



class TestPasswordResetToken:
    """Test cases for PasswordResetToken model."""

    def test_password_reset_token_required_fields(self, app_context, confirmed_user):
        """Test required field validation."""
        # Test missing user_id - this will fail at __init__ level
        with pytest.raises(TypeError):  # user_id is required in __init__
            token = PasswordResetToken(
                token_hash="test-token",
                expires_at=datetime.utcnow() + timedelta(hours=1)
            )

        # Test missing token_hash - this will fail at __init__ level
        with pytest.raises(TypeError):  # token_hash is required in __init__
            token = PasswordResetToken(
                user_id=confirmed_user.id,
                expires_at=datetime.utcnow() + timedelta(hours=1)
            )

        # Test missing expires_at - this will fail at __init__ level
        with pytest.raises(TypeError):  # expires_at is required in __init__
            token = PasswordResetToken(
                user_id=confirmed_user.id,
                token_hash="test-token"
            )

    def test_password_reset_token_hash_uniqueness(self, app_context, confirmed_user):
        """Test token hash uniqueness constraint."""
        token_hash = "unique-token"
        expires_at = datetime.utcnow() + timedelta(hours=1)

        # Create first token
        token1 = PasswordResetToken(
            user_id=confirmed_user.id,
            token_hash=token_hash,
            expires_at=expires_at
        )
        db.session.add(token1)
        db.session.commit()

        # Try to create token with same hash
        token2 = PasswordResetToken(
            user_id=confirmed_user.id,
            token_hash=token_hash,  # Same hash
            expires_at=expires_at
        )
        db.session.add(token2)

        with pytest.raises(IntegrityError):
            db.session.commit()

    def test_password_reset_token_is_valid(self, app_context, confirmed_user):
        """Test token validation logic."""
        # Use the same timezone-aware UTC clock as the application.
        with patch('app.services.time_service.TimeService.get_current_utc') as mock_get_current_utc:
            current_time = datetime(2026, 1, 15, 12, tzinfo=timezone.utc)
            mock_get_current_utc.return_value = current_time

            # Test valid token
            valid_expires_at = current_time + timedelta(hours=1)
            valid_token = PasswordResetToken(
                user_id=confirmed_user.id,
                token_hash="valid-token",
                expires_at=valid_expires_at
            )
            db.session.add(valid_token)
            db.session.commit()

            assert valid_token.is_valid() is True
            for current, expected in [
                (valid_expires_at - timedelta(microseconds=1), True),
                (valid_expires_at, False),
                (valid_expires_at + timedelta(microseconds=1), False),
            ]:
                mock_get_current_utc.return_value = current
                assert valid_token.is_valid() is expected
            mock_get_current_utc.return_value = current_time

            # Test expired token
            expired_expires_at = current_time - timedelta(hours=1)
            expired_token = PasswordResetToken(
                user_id=confirmed_user.id,
                token_hash="expired-token",
                expires_at=expired_expires_at
            )
            db.session.add(expired_token)
            db.session.commit()

            assert expired_token.is_valid() == False

            # Test used token
            used_token = PasswordResetToken(
                user_id=confirmed_user.id,
                token_hash="used-token",
                expires_at=valid_expires_at
            )
            used_token.is_used = True  # Set after creation
            db.session.add(used_token)
            db.session.commit()

            assert used_token.is_valid() == False

    def test_password_reset_token_mark_as_used(self, app_context, confirmed_user):
        """Test marking token as used."""
        expires_at = datetime.utcnow() + timedelta(hours=1)
        token = PasswordResetToken(
            user_id=confirmed_user.id,
            token_hash="mark-used-token",
            expires_at=expires_at
        )

        db.session.add(token)
        db.session.commit()

        db.session.expire_all()
        assert token.user.id == confirmed_user.id
        assert token in confirmed_user.password_reset_tokens
        assert token.created_at is not None
        # Initially not used
        assert token.is_used == False
        assert token.used_at is None

        # Mark as used
        before_mark = datetime.utcnow()
        token.mark_as_used()
        after_mark = datetime.utcnow()

        # Verify token is marked as used
        assert token.is_used == True
        assert token.used_at is not None
        db.session.expire_all()
        assert before_mark <= token.used_at <= after_mark
        assert token.is_valid() is False

    def test_password_reset_token_cleanup_expired(self, app_context, confirmed_user):
        """Test cleanup of expired tokens."""
        # Create expired token
        expired_token = PasswordResetToken(
            user_id=confirmed_user.id,
            token_hash="expired-token",
            expires_at=datetime.utcnow() - timedelta(hours=1)
        )

        # Create valid token
        valid_token = PasswordResetToken(
            user_id=confirmed_user.id,
            token_hash="valid-token",
            expires_at=datetime.utcnow() + timedelta(hours=1)
        )

        db.session.add_all([expired_token, valid_token])
        db.session.commit()

        # Cleanup expired tokens
        cleaned_count = PasswordResetToken.cleanup_expired_tokens()

        # Should clean up expired token
        assert cleaned_count == 1
        assert PasswordResetToken.query.count() == 1
        assert PasswordResetToken.query.filter_by(token_hash='expired-token').first() is None

        # Valid token should still exist
        remaining_token = PasswordResetToken.query.filter_by(token_hash=valid_token.token_hash).first()
        assert remaining_token is not None

    def test_password_reset_token_invalidate_user_tokens(self, app_context, confirmed_user):
        """Test invalidating all tokens for a user."""
        # Create multiple tokens for the same user
        token1 = PasswordResetToken(
            user_id=confirmed_user.id,
            token_hash="token-1",
            expires_at=datetime.utcnow() + timedelta(hours=1)
        )

        token2 = PasswordResetToken(
            user_id=confirmed_user.id,
            token_hash="token-2",
            expires_at=datetime.utcnow() + timedelta(hours=1)
        )

        db.session.add_all([token1, token2])
        db.session.commit()

        other = User(email='other-token-owner@example.test', cpf='11122233344', full_name='Synthetic owner')
        db.session.add(other)
        db.session.flush()
        foreign = PasswordResetToken(user_id=other.id, token_hash='foreign-token',
                                      expires_at=datetime.now(timezone.utc) + timedelta(hours=1))
        db.session.add(foreign)
        db.session.commit()

        # Invalidate all tokens for user
        invalidated_count = PasswordResetToken.invalidate_user_tokens(confirmed_user.id)

        assert invalidated_count == 2

        # Verify tokens are marked as used
        assert token1.is_used == True
        assert token2.is_used == True
        db.session.expire_all()
        assert token1.is_used is True and token2.is_used is True
        assert foreign.is_used is False
        assert foreign.used_at is None



class TestOTPCode:
    """Test cases for OTPCode model."""

    def test_otp_code_creation(self, app_context, confirmed_user):
        """Test basic OTP code creation."""
        # Create form result first
        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            submission_status="completed"
        )
        form_result.generate_share_id()
        db.session.add(form_result)
        db.session.commit()

        expires_at = datetime.utcnow() + timedelta(minutes=10)
        otp = OTPCode(
            share_id=form_result.share_id,
            code="123456",
            email="test@example.com",
            expires_at=expires_at
        )

        db.session.add(otp)
        db.session.commit()

        assert otp.id is not None
        assert otp.share_id == form_result.share_id
        assert otp.code == "123456"
        assert otp.email == "test@example.com"
        assert otp.expires_at == expires_at
        assert otp.is_used == False
        assert otp.created_at is not None

    def test_otp_code_required_fields(self, app_context, confirmed_user):
        """Test required field validation."""
        # Create form result first
        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            submission_status="completed"
        )
        form_result.generate_share_id()
        db.session.add(form_result)
        db.session.commit()

        # Test missing code
        otp = OTPCode(
            share_id=form_result.share_id,
            email="test@example.com",
            expires_at=datetime.utcnow() + timedelta(minutes=10)
        )
        db.session.add(otp)

        with pytest.raises(IntegrityError):
            db.session.commit()

        db.session.rollback()

        # Test missing email
        otp = OTPCode(
            share_id=form_result.share_id,
            code="123456",
            expires_at=datetime.utcnow() + timedelta(minutes=10)
        )
        db.session.add(otp)

        with pytest.raises(IntegrityError):
            db.session.commit()

        db.session.rollback()

        # Test missing expires_at
        otp = OTPCode(
            share_id=form_result.share_id,
            code="123456",
            email="test@example.com"
        )
        db.session.add(otp)

        with pytest.raises(IntegrityError):
            db.session.commit()

    def test_otp_validator_checks_expiry_identity_and_used_state(self, app_context, confirmed_user):
        from app.blueprints.shared_results.utils import validate_otp

        now = datetime(2026, 1, 15, 12, tzinfo=timezone.utc)
        result = FormResult(form_name='form1', user_identifier='patient@example.test',
                            professional_id=str(confirmed_user.id), share_id='synthetic-otp-share')
        db.session.add(result)
        db.session.flush()
        otp = OTPCode(share_id=result.share_id, code='123456', email='recipient@example.test',
                      expires_at=now + timedelta(minutes=10))
        db.session.add(otp)
        db.session.commit()
        db.session.expire_all()
        expires = now + timedelta(minutes=10)
        with patch('app.services.time_service.TimeService.get_current_utc') as clock:
            for current, expected in [
                (expires - timedelta(microseconds=1), True),
                (expires, True),
                (expires + timedelta(microseconds=1), False),
            ]:
                clock.return_value = current
                valid, detail = validate_otp(result.share_id, otp.email, otp.code)
                assert valid is expected
                if expected:
                    assert detail.id == otp.id
            clock.return_value = now
            for share, email, code in [
                ('other-share', otp.email, otp.code),
                (result.share_id, 'other@example.test', otp.code),
                (result.share_id, otp.email, '654321'),
            ]:
                assert validate_otp(share, email, code)[0] is False
            otp.mark_as_used()
            db.session.expire_all()
            assert validate_otp(result.share_id, otp.email, otp.code)[0] is False
