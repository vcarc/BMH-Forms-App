"""Merge multiple heads

Revision ID: dd1d505a3575
Revises: add_form_tracking_fields, 9a4f8c2e1d5f
Create Date: 2025-03-14 14:58:21.425074

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'dd1d505a3575'
down_revision = ('add_form_tracking_fields', '9a4f8c2e1d5f')
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass
