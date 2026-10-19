"""
Unit tests for CVSMember model.
Tests all CVSMember model functionality including data validation and relationships.
"""

import pytest
from datetime import datetime, timedelta
from app.models import CVSMember, User
from app.extensions import db


class TestCVSMemberModel:
    """Test cases for CVSMember model."""

    def test_cvs_member_creation(self, app_context):
        """Test basic CVS member creation."""
        member = CVSMember(
            cpf="123.456.789-01",
            full_name="João Silva Santos",
            id_dav="DAV001"
        )

        db.session.add(member)
        db.session.commit()

        assert member.id is not None
        assert member.cpf == "123.456.789-01"
        assert member.full_name == "João Silva Santos"
        assert member.id_dav == "DAV001"
        assert member.imported == True
        assert member.last_updated is not None

    def test_cvs_member_required_fields(self, app_context):
        """Test required field validation."""
        # Test missing CPF
        member = CVSMember(
            full_name="Test Member"
        )
        db.session.add(member)

        with pytest.raises(Exception):  # CPF is required
            db.session.commit()

        db.session.rollback()

        # Test missing full_name
        member = CVSMember(
            cpf="123.456.789-01"
        )
        db.session.add(member)

        with pytest.raises(Exception):  # full_name is required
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

        with pytest.raises(Exception):  # Should raise integrity error
            db.session.commit()

    def test_cvs_member_default_values(self, app_context):
        """Test default values for CVS member fields."""
        member = CVSMember(
            cpf="123.456.789-01",
            full_name="Test Member"
        )

        # Save to database to trigger default values
        db.session.add(member)
        db.session.commit()

        assert member.id_dav is None
        assert member.imported == True
        assert member.last_updated is not None

    def test_cvs_member_last_updated_timestamp(self, app_context):
        """Test that last_updated is automatically set."""
        before_creation = datetime.utcnow()

        member = CVSMember(
            cpf="123.456.789-01",
            full_name="Test Member"
        )

        db.session.add(member)
        db.session.commit()

        after_creation = datetime.utcnow()

        assert member.last_updated is not None
        assert before_creation <= member.last_updated <= after_creation

    def test_cvs_member_id_dav_optional(self, app_context):
        """Test that id_dav is optional."""
        member = CVSMember(
            cpf="123.456.789-01",
            full_name="Test Member"
            # id_dav not provided
        )

        db.session.add(member)
        db.session.commit()

        assert member.id_dav is None

    def test_cvs_member_id_dav_with_value(self, app_context):
        """Test id_dav with various values."""
        test_id_davs = [
            "DAV001",
            "DAV123456",
            "ID123",
            "12345",
            "ABC-DEF-123",
            "Very Long ID DAV Value That Should Still Work"
        ]

        for i, id_dav in enumerate(test_id_davs):
            member = CVSMember(
                cpf=f"123.456.789-{i:02d}",
                full_name=f"Test Member {i}",
                id_dav=id_dav
            )

            db.session.add(member)
            db.session.commit()

            # Verify id_dav is stored correctly
            assert member.id_dav == id_dav

            # Clean up for next iteration
            db.session.delete(member)
            db.session.commit()

    def test_cvs_member_full_name_validation(self, app_context):
        """Test full_name validation and edge cases."""
        test_names = [
            "João Silva Santos",
            "Maria José da Silva",
            "José",
            "A",  # Single character
            "Very Long Name That Exceeds Normal Length But Should Still Work",
            "Name-With-Hyphens",
            "Name With Numbers 123",
            "Name With Special Chars !@#$%",
            "José María González-López",
            "Dr. João Silva Santos Jr."
        ]

        for i, name in enumerate(test_names):
            member = CVSMember(
                cpf=f"123.456.789-{i:02d}",
                full_name=name
            )

            db.session.add(member)
            db.session.commit()

            # Verify name is stored correctly
            assert member.full_name == name

            # Clean up for next iteration
            db.session.delete(member)
            db.session.commit()

    def test_cvs_member_cpf_formatting(self, app_context):
        """Test CPF formatting and validation."""
        # Test various CPF formats
        cpf_formats = [
            "12345678901",      # No formatting
            "123.456.789-01",   # Standard format
            "123 456 789 01",   # Space separated
        ]

        for i, cpf in enumerate(cpf_formats):
            member = CVSMember(
                cpf=cpf,
                full_name=f"Test Member {i}"
            )

            db.session.add(member)
            db.session.commit()

            # Verify CPF is stored as provided
            assert member.cpf == cpf

            # Clean up for next iteration
            db.session.delete(member)
            db.session.commit()

    def test_cvs_member_query_methods(self, app_context):
        """Test CVS member query methods."""
        # Create test members
        member1 = CVSMember(
            cpf="111.111.111-11",
            full_name="First Member",
            id_dav="DAV001"
        )

        member2 = CVSMember(
            cpf="222.222.222-22",
            full_name="Second Member",
            id_dav="DAV002"
        )

        member3 = CVSMember(
            cpf="333.333.333-33",
            full_name="Third Member"
            # No id_dav
        )

        db.session.add_all([member1, member2, member3])
        db.session.commit()

        # Test querying by CPF
        found_member = CVSMember.query.filter_by(cpf="111.111.111-11").first()
        assert found_member == member1

        # Test querying by full_name
        found_member = CVSMember.query.filter_by(full_name="Second Member").first()
        assert found_member == member2

        # Test querying by id_dav
        found_member = CVSMember.query.filter_by(id_dav="DAV001").first()
        assert found_member == member1

        # Test querying members with id_dav
        members_with_id_dav = CVSMember.query.filter(CVSMember.id_dav.isnot(None)).all()
        assert len(members_with_id_dav) == 2
        assert member1 in members_with_id_dav
        assert member2 in members_with_id_dav
        assert member3 not in members_with_id_dav

        # Test querying members without id_dav
        members_without_id_dav = CVSMember.query.filter(CVSMember.id_dav.is_(None)).all()
        assert len(members_without_id_dav) == 1
        assert member3 in members_without_id_dav

    def test_cvs_member_repr(self, app_context):
        """Test CVS member string representation."""
        member = CVSMember(
            cpf="123.456.789-01",
            full_name="Test Member"
        )

        db.session.add(member)
        db.session.commit()

        expected_repr = "<CVSMember Test Member>"
        assert repr(member) == expected_repr

    def test_cvs_member_deletion(self, app_context):
        """Test CVS member deletion."""
        member = CVSMember(
            cpf="123.456.789-01",
            full_name="Delete Member"
        )

        db.session.add(member)
        db.session.commit()

        member_id = member.id
        assert member_id is not None

        # Delete member
        db.session.delete(member)
        db.session.commit()

        # Verify member is deleted
        deleted_member = db.session.get(CVSMember, member_id)
        assert deleted_member is None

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

        db.session.commit()

        # Verify updates
        assert member.full_name == "Updated Member Name"
        assert member.id_dav == "DAV999"
        # last_updated should remain the same unless explicitly updated
        assert member.last_updated == original_last_updated

    def test_cvs_member_imported_flag(self, app_context):
        """Test imported flag functionality."""
        member = CVSMember(
            cpf="123.456.789-01",
            full_name="Imported Member",
            imported=True
        )

        db.session.add(member)
        db.session.commit()

        assert member.imported == True

        # Update imported flag
        member.imported = False
        db.session.commit()

        assert member.imported == False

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
        user.set_password("CVSPass123!")

        db.session.add(user)
        db.session.commit()

        # Both should exist independently
        assert member.cpf == user.cpf
        # Note: full_name might be different as they are independent entities

    def test_cvs_member_bulk_operations(self, app_context):
        """Test bulk operations on CVS members."""
        # Create multiple members
        members = []
        for i in range(5):
            member = CVSMember(
                cpf=f"123.456.789-{i:02d}",
                full_name=f"Bulk Member {i}",
                id_dav=f"DAV{i:03d}"
            )
            members.append(member)

        db.session.add_all(members)
        db.session.commit()

        # Verify all members were created
        assert CVSMember.query.count() == 5

        # Test bulk query
        all_members = CVSMember.query.all()
        assert len(all_members) == 5

        # Test bulk update
        CVSMember.query.update({"imported": False})
        db.session.commit()

        # Verify all members were updated
        for member in CVSMember.query.all():
            assert member.imported == False

        # Test bulk delete
        CVSMember.query.delete()
        db.session.commit()

        # Verify all members were deleted
        assert CVSMember.query.count() == 0

    def test_cvs_member_search_functionality(self, app_context):
        """Test search functionality for CVS members."""
        # Create test members with different names
        members = [
            CVSMember(cpf="111.111.111-11", full_name="João Silva"),
            CVSMember(cpf="222.222.222-22", full_name="Maria Santos"),
            CVSMember(cpf="333.333.333-33", full_name="José Silva"),
            CVSMember(cpf="444.444.444-44", full_name="Ana Maria"),
        ]

        db.session.add_all(members)
        db.session.commit()

        # Test searching by name (case insensitive)
        silva_members = CVSMember.query.filter(
            CVSMember.full_name.ilike('%silva%')
        ).all()
        assert len(silva_members) == 2

        # Test searching by partial CPF
        cpf_111_members = CVSMember.query.filter(
            CVSMember.cpf.like('111%')
        ).all()
        assert len(cpf_111_members) == 1
        assert cpf_111_members[0].cpf == "111.111.111-11"

        # Test searching by id_dav
        dav_members = CVSMember.query.filter(
            CVSMember.id_dav.like('DAV%')
        ).all()
        assert len(dav_members) == 0  # No id_dav set in this test

    def test_cvs_member_ordering(self, app_context):
        """Test ordering of CVS members."""
        # Create members with different names
        members = [
            CVSMember(cpf="333.333.333-33", full_name="Zebra Member"),
            CVSMember(cpf="111.111.111-11", full_name="Alpha Member"),
            CVSMember(cpf="222.222.222-22", full_name="Beta Member"),
        ]

        db.session.add_all(members)
        db.session.commit()

        # Test ordering by name
        ordered_members = CVSMember.query.order_by(CVSMember.full_name).all()
        assert ordered_members[0].full_name == "Alpha Member"
        assert ordered_members[1].full_name == "Beta Member"
        assert ordered_members[2].full_name == "Zebra Member"

        # Test ordering by CPF
        ordered_by_cpf = CVSMember.query.order_by(CVSMember.cpf).all()
        assert ordered_by_cpf[0].cpf == "111.111.111-11"
        assert ordered_by_cpf[1].cpf == "222.222.222-22"
        assert ordered_by_cpf[2].cpf == "333.333.333-33"
