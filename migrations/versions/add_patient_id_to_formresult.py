"""Add patient_id to FormResult

Revision ID: add_patient_id_to_formresult
Revises: 1448c5f6f5e1
Create Date: 2025-01-08 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = 'add_patient_id_to_formresult'
down_revision = '1448c5f6f5e1'
branch_labels = None
depends_on = None

def upgrade():
    # Add patient_id column (nullable initially)
    op.add_column('form_result', sa.Column('patient_id', sa.Integer(), nullable=True))
    
    # Add foreign key constraint
    op.create_foreign_key('fk_formresult_patient', 'form_result', 'patient', ['patient_id'], ['id'])

def downgrade():
    op.drop_constraint('fk_formresult_patient', 'form_result', type_='foreignkey')
    op.drop_column('form_result', 'patient_id') 