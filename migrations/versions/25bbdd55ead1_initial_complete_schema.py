"""Initial complete schema.

Revision ID: 25bbdd55ead1
Revises:

Repairs the previously empty bootstrap migration for fresh databases. Existing
installations that already applied/stamped this revision do not execute it again.
Security settings and scheduler last_run_time are added by subsequent revisions.
"""

from alembic import op
import sqlalchemy as sa

revision = "25bbdd55ead1"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():

    op.create_table(
        "apscheduler_jobs",
        sa.Column("id", sa.String(length=191), nullable=False),
        sa.Column("next_run_time", sa.Float(precision=25), nullable=True),
        sa.Column("job_state", sa.LargeBinary(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "cvs_member",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("id_dav", sa.String(length=50), nullable=True),
        sa.Column("cpf", sa.String(length=14), nullable=False),
        sa.Column("full_name", sa.String(length=150), nullable=False),
        sa.Column("last_updated", sa.DateTime(), nullable=True),
        sa.Column("imported", sa.Boolean(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("cpf"),
    )
    op.create_table(
        "form",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "security_attempts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("email", sa.String(length=120), nullable=False),
        sa.Column("attempt_type", sa.String(length=20), nullable=False),
        sa.Column("attempted_at", sa.DateTime(), nullable=True),
        sa.Column("was_successful", sa.Boolean(), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_security_attempts_attempted_at"),
        "security_attempts",
        ["attempted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_security_attempts_email"), "security_attempts", ["email"], unique=False
    )
    op.create_table(
        "user",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("email", sa.String(length=120), nullable=True),
        sa.Column("cpf", sa.String(length=14), nullable=False),
        sa.Column("full_name", sa.String(length=150), nullable=False),
        sa.Column("password_hash", sa.String(length=256), nullable=True),
        sa.Column("is_cvs_member", sa.Boolean(), nullable=True),
        sa.Column("is_admin", sa.Boolean(), nullable=True),
        sa.Column("is_confirmed", sa.Boolean(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("is_preregistered", sa.Boolean(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("cpf"),
        sa.UniqueConstraint("email"),
    )
    op.create_table(
        "user_response",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_identifier", sa.String(length=128), nullable=False),
        sa.Column("form_name", sa.String(length=64), nullable=False),
        sa.Column("question_id", sa.Integer(), nullable=False),
        sa.Column("answer", sa.String(length=128), nullable=False),
        sa.Column("professional_id", sa.String(length=128), nullable=True),
        sa.Column("form_token", sa.String(length=100), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "email_verification_tokens",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("token", sa.String(length=100), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("is_used", sa.Boolean(), nullable=True),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["user.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token"),
    )
    op.create_table(
        "password_reset_tokens",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=256), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("is_used", sa.Boolean(), nullable=True),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["user.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_table(
        "patient",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("email", sa.String(length=120), nullable=False),
        sa.Column("professional_id", sa.Integer(), nullable=False),
        sa.Column("last_form_sent", sa.DateTime(), nullable=True),
        sa.Column("form_token", sa.String(length=100), nullable=True),
        sa.ForeignKeyConstraint(
            ["professional_id"],
            ["user.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "form_result",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("form_name", sa.String(length=50), nullable=False),
        sa.Column("form_data", sa.Text(), nullable=True),
        sa.Column("result_data", sa.Text(), nullable=True),
        sa.Column("user_identifier", sa.String(length=255), nullable=False),
        sa.Column("professional_id", sa.String(length=50), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("share_token", sa.String(length=100), nullable=True),
        sa.Column("share_id", sa.String(length=36), nullable=True),
        sa.Column("last_email_sent", sa.DateTime(), nullable=True),
        sa.Column("submission_status", sa.String(length=20), nullable=True),
        sa.Column("recipient_email", sa.String(length=255), nullable=True),
        sa.Column("short_id", sa.String(length=8), nullable=False),
        sa.Column("patient_id", sa.Integer(), nullable=True),
        sa.Column("form_token", sa.String(length=100), nullable=True),
        sa.ForeignKeyConstraint(
            ["patient_id"],
            ["patient.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("form_token"),
        sa.UniqueConstraint("share_id"),
        sa.UniqueConstraint("share_token"),
    )
    op.create_index(
        op.f("ix_form_result_short_id"), "form_result", ["short_id"], unique=True
    )
    op.create_table(
        "otp_codes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("share_id", sa.String(length=36), nullable=True),
        sa.Column("code", sa.String(length=6), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("is_used", sa.Boolean(), nullable=True),
        sa.ForeignKeyConstraint(
            ["share_id"],
            ["form_result.share_id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "result_email_log",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("result_id", sa.Integer(), nullable=False),
        sa.Column("email", sa.String(length=128), nullable=False),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.Column("professional_id", sa.String(length=128), nullable=False),
        sa.ForeignKeyConstraint(
            ["result_id"],
            ["form_result.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade():

    op.drop_table("result_email_log")
    op.drop_table("otp_codes")
    op.drop_table("form_result")
    op.drop_table("patient")
    op.drop_table("password_reset_tokens")
    op.drop_table("email_verification_tokens")
    op.drop_table("user_response")
    op.drop_table("user")
    op.drop_table("security_attempts")
    op.drop_table("form")
    op.drop_table("cvs_member")
    op.drop_table("apscheduler_jobs")
