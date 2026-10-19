"""One schema-initialization path for manual operations and release automation.

The migration application intentionally has no sessions, web routes or scheduler:
those must not create tables or run jobs before Alembic has prepared the schema.
"""

import argparse
from pathlib import Path
import sys

from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from flask import Flask
from flask_migrate import Migrate, upgrade
from sqlalchemy import inspect

from app.extensions import db
from config import configure_app

MIGRATIONS = str(Path(__file__).resolve().parents[1] / "migrations")


class SchemaValidationError(RuntimeError):
    """Actionable schema diagnostics containing no connection or user data."""


def create_migration_app():
    """Use normal environment/secrets without starting application workers."""
    app = Flask(__name__)
    configure_app(app)
    db.init_app(app)
    Migrate(app, db, directory=MIGRATIONS)
    # Register every application model, without constructing the web app.
    from app import models  # noqa: F401

    return app


def application_tables():
    """Exclude extension-owned tables such as Flask-Session's runtime table."""
    return {
        mapper.local_table.name: mapper.local_table
        for mapper in db.Model.registry.mappers
        if mapper.class_.__module__ == "app.models"
    }


def validate_schema(connection):
    """Require the release's revision and all application tables/columns."""
    heads = set(ScriptDirectory(MIGRATIONS).get_heads())
    current = set(MigrationContext.configure(connection).get_current_heads())
    if current != heads:
        raise SchemaValidationError(
            "Database revision does not match this release's migration head"
        )
    inspector = inspect(connection)
    existing = set(inspector.get_table_names())
    required_tables = {
        name: set(table.columns.keys()) for name, table in application_tables().items()
    }
    # Alembic also owns session storage. Validate it without constructing
    # Flask-Session, which could create missing tables during validation.
    required_tables["flask_sessions"] = {"id", "session_id", "data", "expiry"}
    for name, required_columns in required_tables.items():
        if name not in existing:
            raise SchemaValidationError(f"Missing application table: {name}")
        columns = {column["name"] for column in inspector.get_columns(name)}
        missing = required_columns - columns
        if missing:
            raise SchemaValidationError(
                f"Missing columns in {name}: {', '.join(sorted(missing))}"
            )


def initialize_database(app, *, validate_only=False):
    """Apply committed revisions, then validate. Never clear, stamp or seed data."""
    with app.app_context():
        with db.engine.connect() as connection:
            inspector = inspect(connection)
            existing = set(inspector.get_table_names())
            current = MigrationContext.configure(connection).get_current_heads()
            if (
                not validate_only
                and not current
                and existing & application_tables().keys()
            ):
                raise SchemaValidationError(
                    "Application tables exist without a migration revision; "
                    "verify the existing schema and establish its baseline manually"
                )
        if not validate_only:
            upgrade(directory=MIGRATIONS)
        with db.engine.connect() as connection:
            validate_schema(connection)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Apply migrations and validate the application schema"
    )
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="Validate without modifying schema or data",
    )
    args = parser.parse_args(argv)
    app = None
    try:
        app = create_migration_app()
        initialize_database(app, validate_only=args.validate_only)
    except SchemaValidationError as error:
        print(f"Database validation failed: {error}", file=sys.stderr)
        return 1
    except Exception as error:
        # Driver/SDK messages can contain credentials or connection URLs.
        print(
            f"Database initialization failed ({type(error).__name__}). "
            "Inspect migration state before retrying; no automatic reset or stamp was performed.",
            file=sys.stderr,
        )
        return 1
    finally:
        if app is not None:
            with app.app_context():
                db.session.remove()
                db.engine.dispose()
    print("Database schema validated against this release.")
    return 0
