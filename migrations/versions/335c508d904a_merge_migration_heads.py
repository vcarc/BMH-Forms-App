"""Merge migration heads

Revision ID: 335c508d904a
Revises: 3ee6843ae76f, 42e57e2d0607
Create Date: 2025-06-13 19:49:55.438244

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '335c508d904a'
down_revision = ('3ee6843ae76f', '42e57e2d0607')
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass
