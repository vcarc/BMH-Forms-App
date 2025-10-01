"""Fix is_current for completed forms

Revision ID: fix_is_current_completed_forms
Revises: add_is_current_field
Create Date: 2024-07-26 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'fix_is_current_completed_forms'
down_revision = 'add_is_current_field'
branch_labels = None
depends_on = None


def upgrade():
    # Mark all completed forms as current (is_current=True)
    # This ensures completed forms are visible in the dashboard
    op.execute("""
        UPDATE form_result 
        SET is_current = TRUE 
        WHERE submission_status = 'completed'
    """)


def downgrade():
    # No need to rollback this fix
    pass 