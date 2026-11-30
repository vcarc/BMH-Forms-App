"""One schema-initialization path for manual operations and release automation.

The migration application intentionally has no sessions, web routes or scheduler:
those must not create tables or run jobs before Alembic has prepared the schema.
"""

import argparse
import ast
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


# Exit codes of --check; 1 stays "database or other error".
# 13: the database revision is unknown to this image (the database is newer).
EXIT_UP_TO_DATE = 0
EXIT_SAFE_PENDING = 10
EXIT_RISKY_PENDING = 11
EXIT_SCHEMA_TOO_OLD = 12
EXIT_REVISION_UNKNOWN = 13

# Calls that can break the previous release while it still serves traffic.
RISKY_CALLS = {
    "drop_table",
    "drop_column",
    "drop_index",
    "drop_constraint",
    "alter_column",
    "rename_table",
}


class SchemaValidationError(RuntimeError):
    """Actionable schema diagnostics containing no connection or user data."""


class SchemaMissingError(SchemaValidationError):
    """The database lacks a table or column this release's models need."""


class RiskyMigrationError(RuntimeError):
    """Pending migrations hold a risky operation with no written reason."""

    def __init__(self, findings):
        self.findings = findings
        super().__init__("Pending migrations contain risky operations")


def _call_name(node):
    return node.func.attr if isinstance(node.func, ast.Attribute) else None


def _is_safe_select(node):
    """A read-only existence check: conn.execute(text("SELECT ...")) ."""
    if not node.args:
        return False
    arg = node.args[0]
    return (
        isinstance(arg, ast.Call)
        and isinstance(arg.func, ast.Name)
        and arg.func.id == "text"
        and bool(arg.args)
        and isinstance(arg.args[0], ast.Constant)
        and isinstance(arg.args[0].value, str)
        and arg.args[0].value.lstrip().upper().startswith("SELECT")
    )


def _adds_required_column(node):
    for arg in node.args:
        if isinstance(arg, ast.Call) and (
            getattr(arg.func, "attr", getattr(arg.func, "id", None)) == "Column"
        ):
            keywords = {kw.arg: kw.value for kw in arg.keywords}
            nullable = keywords.get("nullable")
            return (
                isinstance(nullable, ast.Constant)
                and nullable.value is False
                and "server_default" not in keywords
            )
    return False


def risky_operations(source):
    """Return the risky operations in upgrade() of a migration's source.

    A module-level BMH_SAFE_REASON string states why the file is safe for the
    previous release, and then nothing is reported. The source is only parsed.
    """
    tree = ast.parse(source)
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and any(
                isinstance(t, ast.Name) and t.id == "BMH_SAFE_REASON"
                for t in node.targets
            )
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
            and node.value.value.strip()
        ):
            return []
    found = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "upgrade":
            for call in ast.walk(node):
                if not isinstance(call, ast.Call):
                    continue
                name = _call_name(call)
                if name in RISKY_CALLS:
                    found.append(f"op.{name}")
                elif name == "add_column" and _adds_required_column(call):
                    found.append("op.add_column (NOT NULL without server_default)")
                elif name == "execute" and not _is_safe_select(call):
                    found.append("execute")
    return found


def pending_scripts(connection):
    """Migration scripts between the database's revision and this image's head."""
    script = ScriptDirectory(MIGRATIONS)
    current = MigrationContext.configure(connection).get_current_heads()
    try:
        applied = (
            {r.revision for r in script.iterate_revisions(current, "base")}
            if current
            else set()
        )
        return [
            r
            for r in script.iterate_revisions("heads", "base")
            if r.revision not in applied
        ]
    except Exception as error:  # a revision this image does not know
        raise SchemaValidationError(
            "Database revision is not part of this release's migration history"
        ) from error


def risky_pending(connection):
    """List 'file: operation' for every risky pending migration."""
    findings = []
    for revision in pending_scripts(connection):
        source = Path(revision.path).read_text(encoding="utf-8")
        for operation in risky_operations(source):
            findings.append(f"{Path(revision.path).name}: {operation}")
    return findings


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


def validate_schema(connection, *, exact_head=True):
    """Require all application tables/columns, and by default the exact head.

    Rollback checks pass exact_head=False: the old image may run on a newer,
    expanded schema as long as every table and column its models need exist.
    """
    if exact_head:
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
            raise SchemaMissingError(f"Missing application table: {name}")
        columns = {column["name"] for column in inspector.get_columns(name)}
        missing = required_columns - columns
        if missing:
            raise SchemaMissingError(
                f"Missing columns in {name}: {', '.join(sorted(missing))}"
            )


def initialize_database(app, *, validate_only=False, allow_risky=False):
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
            with db.engine.connect() as connection:
                # An empty database has no release to protect: nothing to scan.
                has_revision = bool(MigrationContext.configure(connection).get_current_heads())
                findings = risky_pending(connection) if has_revision and not allow_risky else []
            if findings:
                raise RiskyMigrationError(findings)
            upgrade(directory=MIGRATIONS)
        with db.engine.connect() as connection:
            validate_schema(connection)


def check_database(app, *, rollback=False):
    """Read-only schema check. Returns one of the EXIT_* codes."""
    with app.app_context():
        with db.engine.connect() as connection:
            if rollback:
                try:
                    validate_schema(connection, exact_head=False)
                except SchemaMissingError as error:
                    print(f"Schema too old for this image: {error}", file=sys.stderr)
                    return EXIT_SCHEMA_TOO_OLD
                return EXIT_UP_TO_DATE
            script = ScriptDirectory(MIGRATIONS)
            heads = set(script.get_heads())
            current = set(MigrationContext.configure(connection).get_current_heads())
            if current == heads:
                validate_schema(connection)
                return EXIT_UP_TO_DATE
            try:
                for revision in current:
                    script.get_revision(revision)
            except Exception:
                print("Database revision is unknown to this image.", file=sys.stderr)
                return EXIT_REVISION_UNKNOWN
            # An empty database has no release to protect: nothing to scan.
            findings = risky_pending(connection) if current else []
            if findings:
                print_risky(findings)
                return EXIT_RISKY_PENDING
            return EXIT_SAFE_PENDING


def print_risky(findings):
    print(
        "Risky pending migrations (add BMH_SAFE_REASON to the file only if it is "
        "safe for the previous release):",
        file=sys.stderr,
    )
    for finding in findings:
        print(f"  {finding}", file=sys.stderr)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Apply migrations and validate the application schema"
    )
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="Validate without modifying schema or data",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Read-only: exit 0 up to date, 10 safe pending, 11 risky pending, "
        "13 database revision unknown to this image",
    )
    parser.add_argument(
        "--rollback",
        action="store_true",
        help="With --check: exit 12 if this image needs tables or columns the "
        "database lacks; a newer revision is accepted",
    )
    parser.add_argument(
        "--allow-risky",
        action="store_true",
        help="Apply pending migrations even if they hold a risky operation "
        "(only for a maintenance window)",
    )
    args = parser.parse_args(argv)
    if args.rollback and not args.check:
        parser.error("--rollback needs --check")
    app = None
    try:
        app = create_migration_app()
        if args.check:
            return check_database(app, rollback=args.rollback)
        initialize_database(
            app, validate_only=args.validate_only, allow_risky=args.allow_risky
        )
    except RiskyMigrationError as error:
        print_risky(error.findings)
        return EXIT_RISKY_PENDING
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


if __name__ == "__main__":
    sys.exit(main())
