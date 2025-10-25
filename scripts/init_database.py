#!/usr/bin/env python3
"""
Database Initialization Script for Production Deployment
=======================================================

This script ensures the database is properly initialized with:
1. All tables created (via migrations)
2. No data (clean slate)
3. Proper indexes and constraints
4. Database health validation

Usage:
    python scripts/init_database.py [--force] [--validate-only]
"""

import os
import sys
import argparse
import subprocess
from pathlib import Path

# Add the app directory to Python path
sys.path.insert(0, str(Path(__file__).parent.parent))

from app import create_app, db
from flask_migrate import upgrade, current, history
from sqlalchemy import text, inspect
from sqlalchemy.exc import OperationalError


def log(message, level="INFO"):
    """Simple logging function"""
    print(f"[{level}] {message}")


def check_database_connection(app):
    """Check if database is accessible"""
    try:
        with app.app_context():
            # Test basic connection
            db.session.execute(text("SELECT 1"))
            log("✅ Database connection successful")
            return True
    except OperationalError as e:
        log(f"❌ Database connection failed: {e}", "ERROR")
        return False


def get_current_migration_version(app):
    """Get current migration version"""
    try:
        with app.app_context():
            current_rev = current()
            log(f"Current migration version: {current_rev}")
            return current_rev
    except Exception as e:
        log(f"Migration version check failed: {e}", "WARNING")
        return None


def get_all_tables(app):
    """Get list of all tables in database"""
    try:
        with app.app_context():
            inspector = inspect(db.engine)
            tables = inspector.get_table_names()
            log(f"Found {len(tables)} tables in database")
            return tables
    except Exception as e:
        log(f"Failed to get table list: {e}", "ERROR")
        return []


def validate_schema(app):
    """Validate that all expected tables exist"""
    expected_tables = [
        'user', 'cvs_member', 'form_result', 'email_verification_token',
        'password_reset_token', 'security_attempt', 'result_email_log',
        'alembic_version'  # Migration tracking table
    ]
    
    with app.app_context():
        inspector = inspect(db.engine)
        existing_tables = inspector.get_table_names()
        
        missing_tables = []
        for table in expected_tables:
            if table not in existing_tables:
                missing_tables.append(table)
        
        if missing_tables:
            log(f"❌ Missing tables: {missing_tables}", "ERROR")
            return False
        else:
            log("✅ All expected tables present")
            return True


def run_migrations(app, force=False):
    """Run database migrations"""
    try:
        with app.app_context():
            log("🔄 Running database migrations...")
            
            # Check current state
            current_rev = current()
            log(f"Current revision: {current_rev}")
            
            # Run migrations
            upgrade()
            
            # Verify new state
            new_rev = current()
            log(f"New revision: {new_rev}")
            
            if current_rev != new_rev:
                log("✅ Migrations completed successfully")
            else:
                log("ℹ️  Database already up to date")
            
            return True
            
    except Exception as e:
        log(f"❌ Migration failed: {e}", "ERROR")
        return False


def clear_all_data(app, force=False):
    """Clear all data from tables (but keep structure)"""
    if not force:
        log("⚠️  Data clearing requires --force flag", "WARNING")
        return False
    
    try:
        with app.app_context():
            log("🗑️  Clearing all data from tables...")
            
            # Get all tables except alembic_version
            inspector = inspect(db.engine)
            tables = inspector.get_table_names()
            
            # Disable foreign key checks temporarily
            db.session.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
            
            cleared_count = 0
            for table in tables:
                if table != 'alembic_version':
                    try:
                        db.session.execute(text(f"DELETE FROM {table}"))
                        cleared_count += 1
                        log(f"  Cleared table: {table}")
                    except Exception as e:
                        log(f"  Warning: Could not clear {table}: {e}", "WARNING")
            
            # Re-enable foreign key checks
            db.session.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
            
            # Commit the changes
            db.session.commit()
            
            log(f"✅ Cleared data from {cleared_count} tables")
            return True
            
    except Exception as e:
        log(f"❌ Data clearing failed: {e}", "ERROR")
        db.session.rollback()
        return False


def main():
    parser = argparse.ArgumentParser(description="Initialize database for production")
    parser.add_argument("--force", action="store_true", 
                       help="Force operations (required for data clearing)")
    parser.add_argument("--validate-only", action="store_true",
                       help="Only validate database state, don't make changes")
    parser.add_argument("--clear-data", action="store_true",
                       help="Clear all data from tables (requires --force)")
    
    args = parser.parse_args()
    
    log("🚀 Database Initialization Script")
    log("=" * 50)
    
    # Create Flask app
    app = create_app()
    
    # Check database connection
    if not check_database_connection(app):
        log("❌ Cannot proceed without database connection", "ERROR")
        sys.exit(1)
    
    # Validate-only mode
    if args.validate_only:
        log("🔍 Validation mode - checking database state...")
        
        with app.app_context():
            # Check migration status
            current_rev = get_current_migration_version(app)
            
            # Check tables
            tables = get_all_tables(app)
            
            # Validate schema
            schema_valid = validate_schema(app)
            
            if schema_valid and current_rev:
                log("✅ Database validation passed")
                sys.exit(0)
            else:
                log("❌ Database validation failed", "ERROR")
                sys.exit(1)
    
    # Clear data if requested
    if args.clear_data:
        if not clear_all_data(app, args.force):
            log("❌ Data clearing failed", "ERROR")
            sys.exit(1)
    
    # Run migrations
    if not run_migrations(app, args.force):
        log("❌ Migration failed", "ERROR")
        sys.exit(1)
    
    # Final validation
    if not validate_schema(app):
        log("❌ Schema validation failed after migration", "ERROR")
        sys.exit(1)
    
    log("🎉 Database initialization completed successfully!")
    log("=" * 50)


if __name__ == "__main__":
    main()
