"""remove_redundant_form_timestamps

Revision ID: f4fb91127b6a
Revises: e65e0933c608
Create Date: 2025-08-03 21:34:54.766517

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'f4fb91127b6a'
down_revision = 'e65e0933c608'
branch_labels = None
depends_on = None


def upgrade():
    # Remove redundant individual form timestamp fields
    # These are no longer needed since we can get timestamps from FormResult.created_at
    op.drop_column('patient', 'last_form1_sent')
    op.drop_column('patient', 'last_form2_sent')
    op.drop_column('patient', 'last_form3_sent')
    op.drop_column('patient', 'last_form4_sent')


def downgrade():
    # Re-add the redundant fields if needed to rollback
    op.add_column('patient', sa.Column('last_form1_sent', sa.DateTime(), nullable=True))
    op.add_column('patient', sa.Column('last_form2_sent', sa.DateTime(), nullable=True))
    op.add_column('patient', sa.Column('last_form3_sent', sa.DateTime(), nullable=True))
    op.add_column('patient', sa.Column('last_form4_sent', sa.DateTime(), nullable=True))



def downgrade():
    # Re-add the redundant fields if needed to rollback
    op.add_column('patient', sa.Column('last_form1_sent', sa.DateTime(), nullable=True))
    op.add_column('patient', sa.Column('last_form2_sent', sa.DateTime(), nullable=True))
    op.add_column('patient', sa.Column('last_form3_sent', sa.DateTime(), nullable=True))
    op.add_column('patient', sa.Column('last_form4_sent', sa.DateTime(), nullable=True))



def downgrade():
    # Re-add the redundant fields if needed to rollback
    op.add_column('patient', sa.Column('last_form1_sent', sa.DateTime(), nullable=True))
    op.add_column('patient', sa.Column('last_form2_sent', sa.DateTime(), nullable=True))
    op.add_column('patient', sa.Column('last_form3_sent', sa.DateTime(), nullable=True))
    op.add_column('patient', sa.Column('last_form4_sent', sa.DateTime(), nullable=True))
