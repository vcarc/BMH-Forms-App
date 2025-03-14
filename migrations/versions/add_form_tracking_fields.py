"""Add form tracking fields to Patient model

Revision ID: add_form_tracking_fields
Revises: ea5a3ec276c6
Create Date: 2025-03-14 15:15:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'add_form_tracking_fields'
down_revision = 'ea5a3ec276c6'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('patient', sa.Column('forms_in_progress', sa.Text(), nullable=True))
    op.add_column('patient', sa.Column('forms_completed', sa.Text(), nullable=True))
    op.add_column('patient', sa.Column('all_forms_completed', sa.Boolean(), nullable=False, server_default='0'))


def downgrade():
    op.drop_column('patient', 'all_forms_completed')
    op.drop_column('patient', 'forms_completed')
    op.drop_column('patient', 'forms_in_progress')