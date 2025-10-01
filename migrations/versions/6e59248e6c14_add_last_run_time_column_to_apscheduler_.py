"""Add last_run_time column to apscheduler_jobs table

Revision ID: 6e59248e6c14
Revises: 99de770c124d
Create Date: 2025-09-18 19:41:45.193899

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '6e59248e6c14'
down_revision = '99de770c124d'
branch_labels = None
depends_on = None


def upgrade():
    # Add last_run_time column to apscheduler_jobs table for tracking job execution history
    op.add_column('apscheduler_jobs', sa.Column('last_run_time', sa.DateTime(), nullable=True))


def downgrade():
    # Remove last_run_time column from apscheduler_jobs table
    op.drop_column('apscheduler_jobs', 'last_run_time')
