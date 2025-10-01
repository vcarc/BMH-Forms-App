"""remove_legacy_patient_fields

Revision ID: e65e0933c608
Revises: add_patient_id_to_formresult
Create Date: 2025-08-03 21:27:40.592243

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e65e0933c608'
down_revision = 'add_patient_id_to_formresult'
branch_labels = None
depends_on = None


def upgrade():
    # Remove legacy fields from patient table
    # These fields are no longer needed since we use FormResult as single source of truth
    op.drop_column('patient', 'forms_in_progress')
    op.drop_column('patient', 'forms_completed')
    op.drop_column('patient', 'all_forms_completed')


def downgrade():
    # Re-add the legacy fields if needed to rollback
    op.add_column('patient', sa.Column('forms_in_progress', sa.Text(), nullable=True))
    op.add_column('patient', sa.Column('forms_completed', sa.Text(), nullable=True))
    op.add_column('patient', sa.Column('all_forms_completed', sa.Boolean(), nullable=False, server_default='0'))


def downgrade():
    # Re-add the legacy fields if needed to rollback
    op.add_column('patient', sa.Column('forms_in_progress', sa.Text(), nullable=True))
    op.add_column('patient', sa.Column('forms_completed', sa.Text(), nullable=True))
    op.add_column('patient', sa.Column('all_forms_completed', sa.Boolean(), nullable=False, server_default='0'))


def downgrade():
    # Re-add the legacy fields if needed to rollback
    op.add_column('patient', sa.Column('forms_in_progress', sa.Text(), nullable=True))
    op.add_column('patient', sa.Column('forms_completed', sa.Text(), nullable=True))
    op.add_column('patient', sa.Column('all_forms_completed', sa.Boolean(), nullable=False, server_default='0'))
