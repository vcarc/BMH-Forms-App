"""
Unit tests for User model.
Tests all User model functionality including authentication, validation, and relationships.
"""

import pytest
from datetime import datetime, timedelta
from werkzeug.security import check_password_hash, generate_password_hash
from app.models import User, CVSMember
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
        user.set_password("TestPassword123!")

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

    def test_user_repr(self, app_context):
        """Test user string representation."""
        user = User(
            email="test@example.com",
            cpf="123.456.789-01",
            full_name="Test User"
        )

        assert repr(user) == "<User test@example.com>"

    def test_user_repr_when_email_is_none(self, app_context):
        """Test repr when email is None (e.g. preregistered user)."""
        user = User(
            cpf="123.456.789-01",
            full_name="Pre Registered",
            is_preregistered=True,
        )
        db.session.add(user)
        db.session.commit()
        assert user.email is None
        assert repr(user) == "<User None>"

    def test_user_check_password_when_password_hash_none(self, app_context):
        """Test check_password when set_password was never called (password_hash is None) raises."""
        user = User(
            cpf="123.456.789-01",
            full_name="No Password User",
        )
        db.session.add(user)
        db.session.commit()
        assert user.password_hash is None
        with pytest.raises((AttributeError, TypeError)):
            user.check_password("anything")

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

        with pytest.raises(Exception):  # Should raise integrity error
            db.session.commit()

        db.session.rollback()

        # Try to create user with same CPF
        user3 = User(
            email="different@example.com",
            cpf="123.456.789-01",  # Same CPF
            full_name="Test User 3"
        )
        db.session.add(user3)

        with pytest.raises(Exception):  # Should raise integrity error
            db.session.commit()

    def test_user_required_fields(self, app_context):
        """Test required field validation."""
        # Test missing CPF
        user = User(
            email="test@example.com",
            full_name="Test User"
        )
        db.session.add(user)

        with pytest.raises(Exception):  # CPF is required
            db.session.commit()

        db.session.rollback()

        # Test missing full_name
        user = User(
            email="test@example.com",
            cpf="123.456.789-01"
        )
        db.session.add(user)

        with pytest.raises(Exception):  # full_name is required
            db.session.commit()

    def test_user_default_values(self, app_context):
        """Test default values for user fields."""
        user = User(
            cpf="123.456.789-01",
            full_name="Test User"
        )

        # Save to database to trigger default values
        db.session.add(user)
        db.session.commit()

        assert user.is_cvs_member == False
        assert user.is_admin == False
        assert user.is_confirmed == False
        assert user.is_preregistered == False
        assert user.email is None  # Email can be None initially

    def test_user_created_at_timestamp(self, app_context):
        """Test that created_at is automatically set."""
        before_creation = datetime.utcnow()

        user = User(
            cpf="123.456.789-01",
            full_name="Test User"
        )
        db.session.add(user)
        db.session.commit()

        after_creation = datetime.utcnow()

        assert user.created_at is not None
        assert before_creation <= user.created_at <= after_creation

    def test_user_password_strength_validation(self, app_context):
        """Test password strength validation (if implemented)."""
        user = User(
            email="test@example.com",
            cpf="123.456.789-01",
            full_name="Test User"
        )

        # Test various password strengths
        weak_passwords = ["123", "password", "abc", ""]
        strong_passwords = ["StrongPass123!", "ComplexP@ssw0rd", "MySecure123#"]

        for weak_pwd in weak_passwords:
            user.set_password(weak_pwd)
            # The model itself doesn't validate strength, but we can test the hashing works
            assert user.password_hash is not None
            assert user.check_password(weak_pwd) == True

        for strong_pwd in strong_passwords:
            user.set_password(strong_pwd)
            assert user.password_hash is not None
            assert user.check_password(strong_pwd) == True

    def test_user_cpf_formatting(self, app_context):
        """Test CPF formatting and validation."""
        # Test various CPF formats
        cpf_formats = [
            "12345678901",      # No formatting
            "123.456.789-01",   # Standard format
            "123 456 789 01",   # Space separated
        ]

        for cpf in cpf_formats:
            user = User(
                cpf=cpf,
                full_name="Test User"
            )
            db.session.add(user)
            db.session.commit()

            # Verify CPF is stored as provided
            assert user.cpf == cpf

            # Clean up for next iteration
            db.session.delete(user)
            db.session.commit()

    def test_user_relationships(self, app_context):
        """Test user relationships with other models."""
        from app.models import Patient
        user = User(
            email="test@example.com",
            cpf="123.456.789-01",
            full_name="Test User"
        )
        user.set_password("TestPass123!")
        db.session.add(user)
        db.session.commit()

        assert user.id is not None
        # Patient has professional_id FK to user; verify link
        patient = Patient(
            name="Linked Patient",
            email="patient@example.com",
            professional_id=user.id,
        )
        db.session.add(patient)
        db.session.commit()
        assert patient.professional_id == user.id

    def test_user_admin_functionality(self, app_context):
        """Test admin user functionality."""
        admin_user = User(
            email="admin@example.com",
            cpf="111.222.333-44",
            full_name="Admin User",
            is_admin=True,
            is_cvs_member=True,
            is_confirmed=True
        )
        admin_user.set_password("AdminPass123!")

        db.session.add(admin_user)
        db.session.commit()

        assert admin_user.is_admin == True
        assert admin_user.is_cvs_member == True
        assert admin_user.is_confirmed == True

    def test_user_cvs_member_functionality(self, app_context):
        """Test CVS member user functionality."""
        cvs_user = User(
            email="cvs@example.com",
            cpf="555.666.777-88",
            full_name="CVS Member",
            is_cvs_member=True,
            is_confirmed=True
        )
        cvs_user.set_password("CVSPass123!")

        db.session.add(cvs_user)
        db.session.commit()

        assert cvs_user.is_cvs_member == True
        assert cvs_user.is_confirmed == True
        assert cvs_user.is_admin == False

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

    def test_user_confirmation_workflow(self, app_context):
        """Test user confirmation workflow."""
        user = User(
            email="unconfirmed@example.com",
            cpf="123.456.789-01",
            full_name="Unconfirmed User",
            is_confirmed=False
        )
        user.set_password("TestPass123!")

        db.session.add(user)
        db.session.commit()

        # Initially unconfirmed
        assert user.is_confirmed == False

        # Confirm user
        user.is_confirmed = True
        db.session.commit()

        assert user.is_confirmed == True

    def test_user_query_methods(self, app_context):
        """Test user query methods."""
        # Clear any existing users first
        User.query.delete()
        db.session.commit()

        # Create test users
        user1 = User(
            email="user1@example.com",
            cpf="111.111.111-11",
            full_name="User One",
            is_admin=True,
            is_confirmed=True  # Explicitly set to confirmed
        )
        user2 = User(
            email="user2@example.com",
            cpf="222.222.222-22",
            full_name="User Two",
            is_cvs_member=True,
            is_confirmed=True  # Explicitly set to confirmed
        )
        user3 = User(
            email="user3@example.com",
            cpf="333.333.333-33",
            full_name="User Three",
            is_confirmed=False  # Explicitly set to unconfirmed
        )

        db.session.add_all([user1, user2, user3])
        db.session.commit()

        # Test querying by email
        found_user = User.query.filter_by(email="user1@example.com").first()
        assert found_user == user1

        # Test querying by CPF
        found_user = User.query.filter_by(cpf="222.222.222-22").first()
        assert found_user == user2

        # Test querying by admin status
        admin_users = User.query.filter_by(is_admin=True).all()
        assert len(admin_users) == 1
        assert admin_users[0] == user1

        # Test querying by CVS member status
        cvs_users = User.query.filter_by(is_cvs_member=True).all()
        assert len(cvs_users) == 1
        assert cvs_users[0] == user2

        # Test querying by confirmation status
        unconfirmed_users = User.query.filter_by(is_confirmed=False).all()
        assert len(unconfirmed_users) == 1
        assert unconfirmed_users[0] == user3

    def test_user_deletion(self, app_context):
        """Test user deletion."""
        user = User(
            email="delete@example.com",
            cpf="444.444.444-44",
            full_name="Delete User"
        )
        user.set_password("DeletePass123!")

        db.session.add(user)
        db.session.commit()

        user_id = user.id
        assert user_id is not None

        # Delete user
        db.session.delete(user)
        db.session.commit()

        # Verify user is deleted
        deleted_user = db.session.get(User, user_id)
        assert deleted_user is None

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

        # Verify updates
        assert user.full_name == "Updated Name"
        assert user.is_confirmed == True
        assert user.check_password("NewPassword123!") == True
        assert user.check_password("UpdatePass123!") == False  # Old password should not work
