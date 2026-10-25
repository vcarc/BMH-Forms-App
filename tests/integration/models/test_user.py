"""
User persistence, credential and account-default contracts.
"""

import pytest
from datetime import datetime, timezone
from sqlalchemy.exc import IntegrityError
from app.models import User
from app.extensions import db


class TestUserModel:
    """Test cases for User model."""

    def test_user_creation(self, app_context):
        """Test basic user creation."""
        user = User(
            email="test@example.com",
            cpf="123.456.789-01",
            full_name="Test User",
            is_cvs_member=False,
            is_admin=False,
            is_confirmed=True
        )
        db.session.add(user)
        db.session.commit()

        assert user.id is not None
        assert user.email == "test@example.com"
        assert user.cpf == "123.456.789-01"
        assert user.full_name == "Test User"
        assert user.is_cvs_member == False
        assert user.is_admin == False
        assert user.is_confirmed == True
        assert user.is_preregistered == False
        assert user.created_at is not None

    def test_user_password_hashing(self, app_context):
        """Test password hashing and verification."""
        user = User(
            email="test@example.com",
            cpf="123.456.789-01",
            full_name="Test User"
        )

        # Test password setting
        user.set_password("TestPassword123!")
        assert user.password_hash is not None
        assert user.password_hash != "TestPassword123!"  # Should be hashed

        # Test password verification
        assert user.check_password("TestPassword123!") == True
        assert user.check_password("WrongPassword") == False
        assert user.check_password("") == False

    def test_user_authentication_properties(self, app_context):
        """Test Flask-Login authentication properties."""
        user = User(
            email="test@example.com",
            cpf="123.456.789-01",
            full_name="Test User"
        )

        # Test properties before saving to database
        assert user.is_active == True
        assert user.is_authenticated == True
        assert user.is_anonymous == False
        assert user.get_id() == 'None'  # ID is None before saving to database, get_id() returns 'None' string

        # Save to database and test again
        db.session.add(user)
        db.session.commit()
        assert user.get_id() == str(user.id)

    def test_user_check_password_when_password_hash_none(self, app_context):
        """Preregistered accounts cannot authenticate before setting a password."""
        user = User(
            cpf="123.456.789-01",
            full_name="No Password User",
        )
        db.session.add(user)
        db.session.commit()
        assert user.password_hash is None
        assert user.check_password("anything") is False

    def test_user_unique_constraints(self, app_context):
        """Test unique constraints on email and CPF."""
        # Create first user
        user1 = User(
            email="test@example.com",
            cpf="123.456.789-01",
            full_name="Test User 1"
        )
        db.session.add(user1)
        db.session.commit()

        # Try to create user with same email
        user2 = User(
            email="test@example.com",  # Same email
            cpf="987.654.321-00",
            full_name="Test User 2"
        )
        db.session.add(user2)

        with pytest.raises(IntegrityError):
            db.session.commit()

        db.session.rollback()

        # Try to create user with same CPF
        user3 = User(
            email="different@example.com",
            cpf="123.456.789-01",  # Same CPF
            full_name="Test User 3"
        )
        db.session.add(user3)

        with pytest.raises(IntegrityError):
            db.session.commit()

    def test_user_required_fields(self, app_context):
        """Test required field validation."""
        # Test missing CPF
        user = User(
            email="test@example.com",
            full_name="Test User"
        )
        db.session.add(user)

        with pytest.raises(IntegrityError):
            db.session.commit()

        db.session.rollback()

        # Test missing full_name
        user = User(
            email="test@example.com",
            cpf="123.456.789-01"
        )
        db.session.add(user)

        with pytest.raises(IntegrityError):
            db.session.commit()

    def test_user_default_values(self, app_context):
        """Test default values for user fields."""
        user = User(
            cpf="123.456.789-01",
            full_name="Test User"
        )

        before = datetime.now(timezone.utc).replace(tzinfo=None)
        db.session.add(user)
        db.session.commit()
        db.session.expire_all()
        after = datetime.now(timezone.utc).replace(tzinfo=None)
        assert before <= user.created_at <= after

        assert user.is_cvs_member == False
        assert user.is_admin == False
        assert user.is_confirmed == False
        assert user.is_preregistered == False
        assert user.email is None  # Email can be None initially

    def test_user_preregistered_functionality(self, app_context):
        """Test preregistered user functionality."""
        prereg_user = User(
            cpf="999.888.777-66",
            full_name="Pre Registered User",
            is_preregistered=True
        )

        db.session.add(prereg_user)
        db.session.commit()

        assert prereg_user.is_preregistered == True
        assert prereg_user.email is None  # May not have email initially
        assert prereg_user.is_confirmed == False

    def test_user_update(self, app_context):
        """Test user update operations."""
        user = User(
            email="update@example.com",
            cpf="555.555.555-55",
            full_name="Update User",
            is_confirmed=False
        )
        user.set_password("UpdatePass123!")

        db.session.add(user)
        db.session.commit()

        # Update user fields
        user.full_name = "Updated Name"
        user.is_confirmed = True
        user.set_password("NewPassword123!")

        db.session.commit()

        db.session.expire_all()
        # Verify persisted updates, including replacement of the old password.
        assert user.full_name == "Updated Name"
        assert user.is_confirmed == True
        assert user.check_password("NewPassword123!") == True
        assert user.check_password("UpdatePass123!") == False  # Old password should not work
