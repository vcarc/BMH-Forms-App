"""Add last_run_time to apscheduler_jobs

Revision ID: 7f8e9a0b1c2d
Revises: 55b6c2629057
Create Date: 2026-02-26

"""
from alembic import op
from sqlalchemy import text
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '7f8e9a0b1c2d'
down_revision = '55b6c2629057'
branch_labels = None
depends_on = None


def upgrade():
    # Add last_run_time only if column does not exist (idempotent for prod that may have run ALTER manually)
    conn = op.get_bind()
    result = conn.execute(text("""
        SELECT COUNT(*) FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'apscheduler_jobs' AND COLUMN_NAME = 'last_run_time'
    """))
    if result.scalar() == 0:
        op.add_column('apscheduler_jobs', sa.Column('last_run_time', sa.DateTime(), nullable=True))


def downgrade():
    op.drop_column('apscheduler_jobs', 'last_run_time')
