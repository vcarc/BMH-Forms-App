"""Prepare Flask-Session storage before parallel application workers start.

Revision ID: 8a9b0c1d2e3f
Revises: 7f8e9a0b1c2d
"""

from alembic import op
import sqlalchemy as sa

revision = "8a9b0c1d2e3f"
down_revision = "7f8e9a0b1c2d"
branch_labels = None
depends_on = None


def upgrade():
    # Existing installations already have this extension-owned table. Keep all
    # sessions; fresh deployments must prepare it before Gunicorn forks workers.
    if not sa.inspect(op.get_bind()).has_table("flask_sessions"):
        op.create_table(
            "flask_sessions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("session_id", sa.String(255), unique=True),
            sa.Column("data", sa.LargeBinary()),
            sa.Column("expiry", sa.DateTime()),
        )


def downgrade():
    # Older releases also use this table, formerly created by Flask-Session.
    # Retaining it preserves active sessions when rolling back application code.
    pass
