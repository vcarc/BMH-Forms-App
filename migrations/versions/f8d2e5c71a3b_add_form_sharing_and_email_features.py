"""add form sharing and email features

Revision ID: f8d2e5c71a3b
Revises: e6179a370130
Create Date: 2024-04-30 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql
from sqlalchemy.engine.reflection import Inspector

# revision identifiers, used by Alembic.
revision = 'f8d2e5c71a3b'
down_revision = 'e6179a370130'
branch_labels = None
depends_on = None

def has_column(table, column):
    config = op.get_context().config
    engine = op.get_bind()
    insp = Inspector.from_engine(engine)
    has_column = False
    for col in insp.get_columns(table):
        if column == col['name']:
            has_column = True
    return has_column

def upgrade():
    # Drop old OTP columns from form_result if they exist
    with op.batch_alter_table('form_result') as batch_op:
        if has_column('form_result', 'otp_hash'):
            batch_op.drop_column('otp_hash')
        if has_column('form_result', 'otp_created_at'):
            batch_op.drop_column('otp_created_at')
        if has_column('form_result', 'otp_attempts'):
            batch_op.drop_column('otp_attempts')
        if has_column('form_result', 'last_otp_sent_at'):
            batch_op.drop_column('last_otp_sent_at')

    # Add submission status tracking to form_result if it doesn't exist
    if not has_column('form_result', 'submission_status'):
        op.add_column('form_result',
            sa.Column('submission_status', sa.String(length=20), nullable=True)
        )

    # Add share_id and recipient_email to form_result if they don't exist
    if not has_column('form_result', 'share_id'):
        op.add_column('form_result',
            sa.Column('share_id', sa.String(36), nullable=True)
        )
        op.create_unique_constraint('uq_form_result_share_id', 'form_result', ['share_id'])
    
    if not has_column('form_result', 'recipient_email'):
        op.add_column('form_result',
            sa.Column('recipient_email', sa.String(255), nullable=True)
        )
    
    # Create otp_codes table if it doesn't exist
    conn = op.get_bind()
    inspector = Inspector.from_engine(conn)
    if 'otp_codes' not in inspector.get_table_names():
        op.create_table('otp_codes',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('share_id', sa.String(36), nullable=False),
            sa.Column('code', sa.String(6), nullable=False),
            sa.Column('email', sa.String(255), nullable=False),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('expires_at', sa.DateTime(), nullable=False),
            sa.Column('is_used', sa.Boolean(), nullable=False, default=False),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['share_id'], ['form_result.share_id'])
        )
        op.create_index('ix_otp_codes_share_id', 'otp_codes', ['share_id'])

    # Create result_email_log table if it doesn't exist
    if 'result_email_log' not in inspector.get_table_names():
        op.create_table('result_email_log',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('form_result_id', sa.Integer(), nullable=False),
            sa.Column('email', sa.String(255), nullable=False),
            sa.Column('sent_at', sa.DateTime(), nullable=False),
            sa.Column('status', sa.String(20), nullable=False),
            sa.Column('error_message', sa.Text(), nullable=True),
            sa.PrimaryKeyConstraint('id'),
            sa.ForeignKeyConstraint(['form_result_id'], ['form_result.id'])
        )

def downgrade():
    # Drop tables in reverse order
    op.drop_table('result_email_log')
    
    # Drop otp_codes table and its index
    op.drop_index('ix_otp_codes_share_id', table_name='otp_codes')
    op.drop_table('otp_codes')
    
    # Remove form_result columns
    op.drop_constraint('uq_form_result_share_id', 'form_result', type_='unique')
    op.drop_column('form_result', 'recipient_email')
    op.drop_column('form_result', 'share_id')
    op.drop_column('form_result', 'submission_status')

    # Restore old OTP columns
    with op.batch_alter_table('form_result') as batch_op:
        batch_op.add_column(sa.Column('otp_hash', sa.String(128), nullable=True))
        batch_op.add_column(sa.Column('otp_created_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('otp_attempts', sa.Integer(), nullable=True, default=0))
        batch_op.add_column(sa.Column('last_otp_sent_at', sa.DateTime(), nullable=True)) 