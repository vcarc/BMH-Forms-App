"""Add individual form timestamp columns

Revision ID: add_individual_form_timestamps
Revises: dd1d505a3575
Create Date: 2024-03-26 15:50:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'add_individual_form_timestamps'
down_revision = 'dd1d505a3575'
branch_labels = None
depends_on = None


def upgrade():
    # Add individual form timestamp columns
    op.add_column('patient', sa.Column('last_form1_sent', sa.DateTime(), nullable=True))
    op.add_column('patient', sa.Column('last_form2_sent', sa.DateTime(), nullable=True))
    op.add_column('patient', sa.Column('last_form3_sent', sa.DateTime(), nullable=True))
    op.add_column('patient', sa.Column('last_form4_sent', sa.DateTime(), nullable=True))


def downgrade():
    # Remove individual form timestamp columns
    op.drop_column('patient', 'last_form1_sent')
    op.drop_column('patient', 'last_form2_sent')
    op.drop_column('patient', 'last_form3_sent')
    op.drop_column('patient', 'last_form4_sent') 