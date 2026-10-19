"""
Unit tests for Form model.
"""

import pytest
from app.models import Form
from app.extensions import db


@pytest.mark.models
class TestFormModel:
    """Test Form model."""

    def test_form_creation(self, app_context):
        form = Form(name="Test Form")
        db.session.add(form)
        db.session.commit()
        assert form.id is not None
        assert form.name == "Test Form"

    def test_repr(self, app_context):
        form = Form(name="My Form")
        db.session.add(form)
        db.session.commit()
        assert "My Form" in repr(form)

    def test_form_name_required(self, app_context):
        """Test that name is required (nullable=False)."""
        form = Form()  # name not set
        db.session.add(form)
        with pytest.raises(Exception):
            db.session.commit()
        db.session.rollback()