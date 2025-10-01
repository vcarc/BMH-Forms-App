"""Add is_current field to FormResult table

Revision ID: add_is_current_field
Revises: (latest migration)
Create Date: 2024-01-01 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'add_is_current_field'
down_revision = 'b16ea7bbf5e5'
branch_labels = None
depends_on = None


def upgrade():
    # Check if column already exists before adding it
    from sqlalchemy import text
    connection = op.get_bind()
    result = connection.execute(text("""
        SELECT COUNT(*) 
        FROM information_schema.columns 
        WHERE table_name='form_result' 
        AND column_name='is_current' 
        AND table_schema=DATABASE()
    """))
    column_exists = result.scalar() > 0
    
    if not column_exists:
        # Add is_current column with default value True
        op.add_column('form_result', sa.Column('is_current', sa.Boolean(), nullable=True, default=True))
    
    # Update existing records to have is_current=True
    # This ensures all current records are marked as current
    op.execute("UPDATE form_result SET is_current = TRUE WHERE is_current IS NULL")
    
    # Make the column non-nullable after setting default values (MySQL specific syntax)
    op.alter_column('form_result', 'is_current', 
                   existing_type=sa.Boolean(), 
                   nullable=False)


def downgrade():
    # Remove the is_current column
    op.drop_column('form_result', 'is_current') 