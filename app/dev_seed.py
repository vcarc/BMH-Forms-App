"""Small repeatable local bootstrap, separate from production initialization."""

import click
from flask import current_app
from flask.cli import with_appcontext

from app.extensions import db
from app.models import CVSMember, User

ADMIN_EMAIL = "admin@example.test"
ADMIN_PASSWORD = "LocalDev123!"
ADMIN_CPF = "529.982.247-25"
REGISTRATION_CPF = "111.444.777-35"


@click.command("seed-dev")
@with_appcontext
def seed_dev_command():
    """Create local login and registration fixtures, preserving existing data."""
    if current_app.config.get("APP_ENV") != "development":
        raise click.ClickException("seed-dev is available only in development")
    try:
        admin = User.query.filter_by(email=ADMIN_EMAIL).first()
        if admin is not None and (admin.cpf != ADMIN_CPF or not admin.is_admin):
            raise click.ClickException(
                "Reserved development email belongs to another account"
            )
        if admin is None:
            admin = User(
                email=ADMIN_EMAIL,
                cpf=ADMIN_CPF,
                full_name="Local Development Admin",
                is_admin=True,
                is_confirmed=True,
                is_cvs_member=True,
            )
            admin.set_password(ADMIN_PASSWORD)
            db.session.add(admin)
        if not CVSMember.query.filter_by(cpf=REGISTRATION_CPF).first():
            db.session.add(
                CVSMember(cpf=REGISTRATION_CPF, full_name="Local Registration User")
            )
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    click.echo("Development fixtures ready. See README for the local-only login.")
