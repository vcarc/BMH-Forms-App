"""
Unit tests for token models (EmailVerificationToken, PasswordResetToken, OTPCode).
Tests all token model functionality including expiration, validation, and cleanup.
"""

import pytest
from datetime import datetime, timedelta
from werkzeug.security import generate_password_hash
from unittest.mock import patch
from app.models import EmailVerificationToken, PasswordResetToken, OTPCode, User, FormResult
from app.extensions import db


class TestEmailVerificationToken:
    """Test cases for EmailVerificationToken model."""

    def test_email_verification_token_creation(self, app_context, unconfirmed_user):
        """Test basic email verification token creation."""
        expires_at = datetime.utcnow() + timedelta(hours=24)
        token = EmailVerificationToken(
            user_id=unconfirmed_user.id,
            token="test-token-123",
            expires_at=expires_at
        )

        db.session.add(token)
        db.session.commit()

        assert token.id is not None
        assert token.user_id == unconfirmed_user.id
        assert token.token == "test-token-123"
        assert token.expires_at == expires_at
        assert token.is_used == False
        assert token.used_at is None
        assert token.created_at is not None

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

        with pytest.raises(Exception):  # Should raise integrity error
            db.session.commit()

    def test_email_verification_token_is_valid(self, app_context, unconfirmed_user):
        """Test token validation logic."""
        # Mock TimeService to return timezone-naive datetime
        with patch('app.services.time_service.TimeService.get_current_utc') as mock_get_current_utc:
            current_time = datetime.utcnow()
            mock_get_current_utc.return_value = current_time

            # Test valid token - use timezone-naive datetime to match model storage
            valid_expires_at = current_time + timedelta(hours=1)
            valid_token = EmailVerificationToken(
                user_id=unconfirmed_user.id,
                token="valid-token",
                expires_at=valid_expires_at
            )
            db.session.add(valid_token)
            db.session.commit()

            assert valid_token.is_valid() == True

            # Test expired token - use timezone-naive datetime to match model storage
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
        assert before_mark <= token.used_at <= after_mark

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
        assert cleaned_count >= 3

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

        # Invalidate all tokens for user
        invalidated_count = EmailVerificationToken.invalidate_user_tokens(unconfirmed_user.id)

        assert invalidated_count == 2

        # Verify tokens are marked as used
        assert token1.is_used == True
        assert token2.is_used == True

    def test_email_verification_token_relationship_with_user(self, app_context, unconfirmed_user):
        """Test relationship with User model."""
        token = EmailVerificationToken(
            user_id=unconfirmed_user.id,
            token="relationship-token",
            expires_at=datetime.utcnow() + timedelta(hours=1)
        )

        db.session.add(token)
        db.session.commit()

        # Test relationship
        assert token.user == unconfirmed_user
        assert token in unconfirmed_user.email_verification_tokens


class TestPasswordResetToken:
    """Test cases for PasswordResetToken model."""

    def test_password_reset_token_creation(self, app_context, confirmed_user):
        """Test basic password reset token creation."""
        token_hash = generate_password_hash("reset-token-123")
        expires_at = datetime.utcnow() + timedelta(hours=1)

        token = PasswordResetToken(
            user_id=confirmed_user.id,
            token_hash=token_hash,
            expires_at=expires_at
        )

        db.session.add(token)
        db.session.commit()

        assert token.id is not None
        assert token.user_id == confirmed_user.id
        assert token.token_hash == token_hash
        assert token.expires_at == expires_at
        assert token.is_used == False
        assert token.used_at is None
        assert token.created_at is not None

    def test_password_reset_token_required_fields(self, app_context, confirmed_user):
        """Test required field validation."""
        # Test missing user_id - this will fail at __init__ level
        with pytest.raises(TypeError):  # user_id is required in __init__
            token = PasswordResetToken(
                token_hash=generate_password_hash("test-token"),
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
                token_hash=generate_password_hash("test-token")
            )

    def test_password_reset_token_hash_uniqueness(self, app_context, confirmed_user):
        """Test token hash uniqueness constraint."""
        token_hash = generate_password_hash("unique-token")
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

        with pytest.raises(Exception):  # Should raise integrity error
            db.session.commit()

    def test_password_reset_token_is_valid(self, app_context, confirmed_user):
        """Test token validation logic."""
        # Mock TimeService to return timezone-naive datetime
        with patch('app.services.time_service.TimeService.get_current_utc') as mock_get_current_utc:
            current_time = datetime.utcnow()
            mock_get_current_utc.return_value = current_time

            # Test valid token
            valid_expires_at = current_time + timedelta(hours=1)
            valid_token = PasswordResetToken(
                user_id=confirmed_user.id,
                token_hash=generate_password_hash("valid-token"),
                expires_at=valid_expires_at
            )
            db.session.add(valid_token)
            db.session.commit()

            assert valid_token.is_valid() == True

            # Test expired token
            expired_expires_at = current_time - timedelta(hours=1)
            expired_token = PasswordResetToken(
                user_id=confirmed_user.id,
                token_hash=generate_password_hash("expired-token"),
                expires_at=expired_expires_at
            )
            db.session.add(expired_token)
            db.session.commit()

            assert expired_token.is_valid() == False

            # Test used token
            used_token = PasswordResetToken(
                user_id=confirmed_user.id,
                token_hash=generate_password_hash("used-token"),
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
            token_hash=generate_password_hash("mark-used-token"),
            expires_at=expires_at
        )

        db.session.add(token)
        db.session.commit()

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
        assert before_mark <= token.used_at <= after_mark

    def test_password_reset_token_cleanup_expired(self, app_context, confirmed_user):
        """Test cleanup of expired tokens."""
        # Create expired token
        expired_token = PasswordResetToken(
            user_id=confirmed_user.id,
            token_hash=generate_password_hash("expired-token"),
            expires_at=datetime.utcnow() - timedelta(hours=1)
        )

        # Create valid token
        valid_token = PasswordResetToken(
            user_id=confirmed_user.id,
            token_hash=generate_password_hash("valid-token"),
            expires_at=datetime.utcnow() + timedelta(hours=1)
        )

        db.session.add_all([expired_token, valid_token])
        db.session.commit()

        # Cleanup expired tokens
        cleaned_count = PasswordResetToken.cleanup_expired_tokens()

        # Should clean up expired token
        assert cleaned_count == 1

        # Valid token should still exist
        remaining_token = PasswordResetToken.query.filter_by(token_hash=valid_token.token_hash).first()
        assert remaining_token is not None

    def test_password_reset_token_invalidate_user_tokens(self, app_context, confirmed_user):
        """Test invalidating all tokens for a user."""
        # Create multiple tokens for the same user
        token1 = PasswordResetToken(
            user_id=confirmed_user.id,
            token_hash=generate_password_hash("token-1"),
            expires_at=datetime.utcnow() + timedelta(hours=1)
        )

        token2 = PasswordResetToken(
            user_id=confirmed_user.id,
            token_hash=generate_password_hash("token-2"),
            expires_at=datetime.utcnow() + timedelta(hours=1)
        )

        db.session.add_all([token1, token2])
        db.session.commit()

        # Invalidate all tokens for user
        invalidated_count = PasswordResetToken.invalidate_user_tokens(confirmed_user.id)

        assert invalidated_count == 2

        # Verify tokens are marked as used
        assert token1.is_used == True
        assert token2.is_used == True

    def test_password_reset_token_relationship_with_user(self, app_context, confirmed_user):
        """Test relationship with User model."""
        token = PasswordResetToken(
            user_id=confirmed_user.id,
            token_hash=generate_password_hash("relationship-token"),
            expires_at=datetime.utcnow() + timedelta(hours=1)
        )

        db.session.add(token)
        db.session.commit()

        # Test relationship
        assert token.user == confirmed_user
        assert token in confirmed_user.password_reset_tokens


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

        with pytest.raises(Exception):  # code is required
            db.session.commit()

        db.session.rollback()

        # Test missing email
        otp = OTPCode(
            share_id=form_result.share_id,
            code="123456",
            expires_at=datetime.utcnow() + timedelta(minutes=10)
        )
        db.session.add(otp)

        with pytest.raises(Exception):  # email is required
            db.session.commit()

        db.session.rollback()

        # Test missing expires_at
        otp = OTPCode(
            share_id=form_result.share_id,
            code="123456",
            email="test@example.com"
        )
        db.session.add(otp)

        with pytest.raises(Exception):  # expires_at is required
            db.session.commit()

    def test_otp_code_is_valid(self, app_context, confirmed_user):
        """Test OTP validation logic."""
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

        # Mock TimeService to return timezone-naive datetime
        with patch('app.services.time_service.TimeService.get_current_utc') as mock_get_current_utc:
            current_time = datetime.utcnow()
            mock_get_current_utc.return_value = current_time

            # Test valid OTP
            valid_expires_at = current_time + timedelta(minutes=5)
            valid_otp = OTPCode(
                share_id=form_result.share_id,
                code="123456",
                email="test@example.com",
                expires_at=valid_expires_at
            )
            db.session.add(valid_otp)
            db.session.commit()

            assert valid_otp.is_valid() == True

            # Test expired OTP
            expired_expires_at = current_time - timedelta(minutes=1)
            expired_otp = OTPCode(
                share_id=form_result.share_id,
                code="654321",
                email="test@example.com",
                expires_at=expired_expires_at
            )
            db.session.add(expired_otp)
            db.session.commit()

            assert expired_otp.is_valid() == False

            # Test used OTP
            used_otp = OTPCode(
                share_id=form_result.share_id,
                code="111111",
                email="test@example.com",
                expires_at=valid_expires_at
            )
            used_otp.is_used = True  # Set after creation
            db.session.add(used_otp)
            db.session.commit()

            assert used_otp.is_valid() == False

    def test_otp_code_mark_as_used(self, app_context, confirmed_user):
        """Test marking OTP as used."""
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

        # Initially not used
        assert otp.is_used == False

        # Mark as used
        otp.mark_as_used()

        # Verify OTP is marked as used
        assert otp.is_used == True

    def test_otp_code_relationship_with_form_result(self, app_context, confirmed_user):
        """Test relationship with FormResult model."""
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

        otp = OTPCode(
            share_id=form_result.share_id,
            code="123456",
            email="test@example.com",
            expires_at=datetime.utcnow() + timedelta(minutes=10)
        )

        db.session.add(otp)
        db.session.commit()

        # Test relationship
        assert otp.share_id == form_result.share_id

    def test_otp_code_query_methods(self, app_context, confirmed_user):
        """Test OTP code query methods."""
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

        # Create OTP codes
        otp1 = OTPCode(
            share_id=form_result.share_id,
            code="111111",
            email="test1@example.com",
            expires_at=datetime.utcnow() + timedelta(minutes=10)
        )

        otp2 = OTPCode(
            share_id=form_result.share_id,
            code="222222",
            email="test2@example.com",
            expires_at=datetime.utcnow() + timedelta(minutes=10)
        )

        db.session.add_all([otp1, otp2])
        db.session.commit()

        # Test querying by share_id
        share_otps = OTPCode.query.filter_by(share_id=form_result.share_id).all()
        assert len(share_otps) == 2
        assert otp1 in share_otps
        assert otp2 in share_otps

        # Test querying by email
        email_otp = OTPCode.query.filter_by(email="test1@example.com").first()
        assert email_otp == otp1

        # Test querying by code
        code_otp = OTPCode.query.filter_by(code="222222").first()
        assert code_otp == otp2
