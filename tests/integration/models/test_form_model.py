"""
Schema contract for the legacy Form table.
"""

import pytest
from sqlalchemy.exc import IntegrityError
from app.models import Form
from app.extensions import db


@pytest.mark.models
class TestFormModel:
    """Test Form model."""



    def test_form_name_required(self, app_context):
        """Test that name is required (nullable=False)."""
        form = Form()  # name not set
        db.session.add(form)
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()
