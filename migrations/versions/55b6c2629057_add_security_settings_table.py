"""Add security_settings table

Revision ID: 55b6c2629057
Revises: 25bbdd55ead1
Create Date: 2025-11-20 13:24:31.000000

"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '55b6c2629057'
down_revision = '25bbdd55ead1'
branch_labels = None
depends_on = None


def upgrade():
    # Create security_settings table
    op.create_table(
        'security_settings',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('setting_key', sa.String(length=100), nullable=False),
        sa.Column('setting_value', sa.Text(), nullable=True),
        sa.Column('setting_type', sa.String(length=20), nullable=False, server_default='string'),
        sa.Column('description', sa.String(length=500), nullable=True),
        sa.Column('updated_by', sa.Integer(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['updated_by'], ['user.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('setting_key')
    )
    
    # Create index on setting_key for faster lookups
    op.create_index('ix_security_settings_setting_key', 'security_settings', ['setting_key'], unique=False)


def downgrade():
    # Drop index
    op.drop_index('ix_security_settings_setting_key', table_name='security_settings')
    
    # Drop table
    op.drop_table('security_settings')

