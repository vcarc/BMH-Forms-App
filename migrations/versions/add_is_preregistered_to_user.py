"""Add is_preregistered column to User model

Revision ID: add_is_preregistered
Revises: f8d2e5c71a3b
Create Date: 2025-05-08 17:25:00.000000

"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = 'add_is_preregistered'
down_revision = 'f8d2e5c71a3b'
branch_labels = None
depends_on = None

def upgrade():
    # Add is_preregistered column to user table
    with op.batch_alter_table('user', schema=None) as batch_op:
        batch_op.add_column(sa.Column('is_preregistered', sa.Boolean(), nullable=True))
    
    # Set default value for existing records
    op.execute("UPDATE user SET is_preregistered = FALSE WHERE is_preregistered IS NULL")

def downgrade():
    # Remove is_preregistered column from user table
    with op.batch_alter_table('user', schema=None) as batch_op:
        batch_op.drop_column('is_preregistered') 