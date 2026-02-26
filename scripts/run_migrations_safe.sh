#!/bin/bash
# Safe Alembic migration runner - avoids SSH disconnection issues
# Uses one-off container to prevent SSH hangs
# Automatically creates backup before running migrations

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
LOG_FILE="${PROJECT_ROOT}/migrations.log"
BACKUP_DIR="${PROJECT_ROOT}/backups"

cd "$PROJECT_ROOT"

# Create backups directory if it doesn't exist
mkdir -p "$BACKUP_DIR"

# Check if DB_ROOT_PASSWORD is set
if [ -z "${DB_ROOT_PASSWORD:-}" ]; then
    echo "❌ Error: DB_ROOT_PASSWORD environment variable is not set"
    echo "Please set it before running migrations:"
    echo "  export DB_ROOT_PASSWORD=\$(aws ssm get-parameter --name /bmh/prod/db-root-password --with-decryption --query Parameter.Value --output text --region sa-east-1)"
    exit 1
fi

# Get current migration version before backup
echo "📋 Checking current database state..."
if ! CURRENT_VERSION=$(docker-compose -f docker-compose.prod.yml exec -T web flask db current 2>&1 | head -1 | awk '{print $1}'); then
    echo "⚠️  Warning: Could not determine current migration version"
    CURRENT_VERSION="unknown"
fi
echo "Current migration version: $CURRENT_VERSION"

# Create backup with timestamp
BACKUP_TIMESTAMP=$(date +'%Y%m%d_%H%M%S')
BACKUP_FILE="${BACKUP_DIR}/backup_before_migration_${BACKUP_TIMESTAMP}.sql"

echo ""
echo "💾 Creating database backup..."
echo "Backup file: $BACKUP_FILE"

# Check if database container is running
if ! docker-compose -f docker-compose.prod.yml ps db | grep -q "Up"; then
    echo "❌ Error: Database container is not running"
    exit 1
fi

# Create backup using mysqldump
echo "Creating backup (this may take a moment)..."
if ! docker-compose -f docker-compose.prod.yml exec -T db mysqldump \
    -u root \
    -p"${DB_ROOT_PASSWORD}" \
    --single-transaction \
    --routines \
    --triggers \
    bmh_db > "$BACKUP_FILE" 2>&1; then
    echo "❌ Error: Failed to create backup"
    echo "Please check:"
    echo "  1. Database container is running"
    echo "  2. DB_ROOT_PASSWORD is correct"
    echo "  3. Database 'bmh_db' exists"
    rm -f "$BACKUP_FILE"  # Remove empty/invalid backup file
    exit 1
fi

# Verify backup was created and has content
if [ ! -f "$BACKUP_FILE" ]; then
    echo "❌ Error: Backup file was not created"
    exit 1
fi

BACKUP_SIZE=$(du -h "$BACKUP_FILE" | cut -f1)
BACKUP_SIZE_BYTES=$(stat -f%z "$BACKUP_FILE" 2>/dev/null || stat -c%s "$BACKUP_FILE" 2>/dev/null || echo "0")

if [ "$BACKUP_SIZE_BYTES" -eq 0 ]; then
    echo "❌ Error: Backup file is empty (0 bytes)"
    echo "This indicates the backup failed silently"
    rm -f "$BACKUP_FILE"
    exit 1
fi

# Check if backup contains SQL content (basic validation)
if ! grep -q "CREATE TABLE\|INSERT INTO\|-- Dump" "$BACKUP_FILE" 2>/dev/null; then
    echo "⚠️  Warning: Backup file may be invalid (no SQL content detected)"
    echo "Backup file contains:"
    head -5 "$BACKUP_FILE"
    if [ -t 0 ]; then
        # Interactive mode - ask user
        read -p "Continue anyway? (y/N): " -n 1 -r
        echo
        if [[ ! $REPLY =~ ^[Yy]$ ]]; then
            rm -f "$BACKUP_FILE"
            exit 1
        fi
    else
        # Non-interactive mode - fail safe
        echo "❌ Error: Backup validation failed and running in non-interactive mode"
        echo "Aborting for safety. Please run interactively or fix backup issues."
        rm -f "$BACKUP_FILE"
        exit 1
    fi
fi

echo "✅ Backup created successfully (Size: $BACKUP_SIZE)"

echo ""
echo "🚀 Running Alembic migrations in a one-off container..."
echo "Logging to: $LOG_FILE"

# Run in one-off container with no TTY and output to file
docker-compose -f docker-compose.prod.yml run --rm \
    -T \
    -e FLASK_DEBUG=0 \
    web flask db upgrade 2>&1 | tee "$LOG_FILE"

EXIT_CODE=${PIPESTATUS[0]}

if [ $EXIT_CODE -eq 0 ]; then
    echo ""
    echo "✅ Migrations completed successfully!"
    echo "Log saved to: $LOG_FILE"
    
    # Quick verification
    if ! NEW_VERSION=$(docker-compose -f docker-compose.prod.yml exec -T web flask db current 2>&1 | head -1 | awk '{print $1}'); then
        echo "⚠️  Warning: Could not verify new migration version"
        NEW_VERSION="unknown"
    fi
    echo "New migration version: $NEW_VERSION"
    
    echo ""
    echo "📦 Backup saved at: $BACKUP_FILE"
    echo "   (Keep this backup until you verify the migration is working correctly)"
    echo ""
    echo "📋 Next steps:"
    echo "  1. If you updated code, rebuild web container:"
    echo "     docker-compose -f docker-compose.prod.yml up -d --build web --no-deps"
    echo ""
    echo "  2. Verify application is working:"
    echo "     docker-compose -f docker-compose.prod.yml exec -T web curl -f http://localhost:5000/health"
    echo ""
    echo "  3. Check application logs:"
    echo "     docker-compose -f docker-compose.prod.yml logs -f web"
else
    echo ""
    echo "❌ Migration failed with exit code $EXIT_CODE"
    echo "Check log file: $LOG_FILE"
    echo ""
    echo "🔄 To rollback:"
    echo "  1. Restore from backup:"
    echo "     docker-compose -f docker-compose.prod.yml exec -T db mysql -u root -p\"\${DB_ROOT_PASSWORD}\" bmh_db < $BACKUP_FILE"
    echo ""
    echo "  2. Or rollback migration:"
    echo "     docker-compose -f docker-compose.prod.yml exec -T web flask db downgrade $CURRENT_VERSION"
    echo ""
    echo "📦 Backup is available at: $BACKUP_FILE"
    exit $EXIT_CODE
fi








