"""
Membership schema, persisted updates and independence from login accounts.
"""

import pytest
from datetime import datetime, timezone
from sqlalchemy.exc import IntegrityError
from app.models import CVSMember, User
from app.extensions import db


class TestCVSMemberModel:
    """Test cases for CVSMember model."""

    def test_cvs_member_creation(self, app_context):
        """Test basic CVS member creation."""
        member = CVSMember(
            cpf="123.456.789-01",
            full_name="Synthetic Mémbro",
            id_dav="DAV001"
        )

        before = datetime.now(timezone.utc).replace(tzinfo=None)
        db.session.add(member)
        db.session.commit()
        db.session.expire_all()
        after = datetime.now(timezone.utc).replace(tzinfo=None)
        assert before <= member.last_updated <= after

        assert member.id is not None
        assert member.cpf == "123.456.789-01"
        assert member.full_name == "Synthetic Mémbro"
        assert member.id_dav == "DAV001"
        assert member.imported == True
        assert member.last_updated is not None
        optional = CVSMember(cpf='987.654.321-00', full_name='Optional DAV')
        db.session.add(optional)
        db.session.commit()
        db.session.expire_all()
        assert optional.id_dav is None
        assert optional.imported is True

    def test_cvs_member_required_fields(self, app_context):
        """Test required field validation."""
        # Test missing CPF
        member = CVSMember(
            full_name="Test Member"
        )
        db.session.add(member)

        with pytest.raises(IntegrityError):
            db.session.commit()

        db.session.rollback()

        # Test missing full_name
        member = CVSMember(
            cpf="123.456.789-01"
        )
        db.session.add(member)

        with pytest.raises(IntegrityError):
            db.session.commit()

    def test_cvs_member_cpf_uniqueness(self, app_context):
        """Test CPF uniqueness constraint."""
        # Create first member
        member1 = CVSMember(
            cpf="123.456.789-01",
            full_name="First Member"
        )
        db.session.add(member1)
        db.session.commit()

        # Try to create member with same CPF
        member2 = CVSMember(
            cpf="123.456.789-01",  # Same CPF
            full_name="Second Member"
        )
        db.session.add(member2)

        with pytest.raises(IntegrityError):
            db.session.commit()

    def test_cvs_member_update(self, app_context):
        """Test CVS member update operations."""
        member = CVSMember(
            cpf="123.456.789-01",
            full_name="Update Member"
        )

        db.session.add(member)
        db.session.commit()

        original_last_updated = member.last_updated

        # Update member fields
        member.full_name = "Updated Member Name"
        member.id_dav = "DAV999"
        member.imported = False
        db.session.commit()
        db.session.expire_all()

        # Verify updates
        assert member.full_name == "Updated Member Name"
        assert member.id_dav == "DAV999"
        assert member.imported is False
        # last_updated should remain the same unless explicitly updated
        assert member.last_updated == original_last_updated

    def test_cvs_member_relationship_with_users(self, app_context):
        """Test CVS member relationship with users (if exists)."""
        # Create CVS member
        member = CVSMember(
            cpf="123.456.789-01",
            full_name="CVS Member"
        )

        db.session.add(member)
        db.session.commit()

        # Create user with same CPF
        user = User(
            email="cvs@example.com",
            cpf="123.456.789-01",
            full_name="CVS User",
            is_cvs_member=True
        )

        db.session.add(user)
        db.session.commit()

        # Both should exist independently
        assert member.cpf == user.cpf
        user_id = user.id
        db.session.delete(member)
        db.session.commit()
        db.session.expire_all()
        assert db.session.get(User, user_id).full_name == 'CVS User'
        assert CVSMember.query.count() == 0
