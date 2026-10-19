#!/bin/bash
# Back up MySQL before applying and validating Alembic migrations.
# Runs synchronously; use tmux when deploying over an unreliable SSH connection.

set -euo pipefail
# Database dumps and migration logs can contain application data.
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
LOG_FILE="${PROJECT_ROOT}/migrations.log"
BACKUP_DIR="${PROJECT_ROOT}/backups"

cd "$PROJECT_ROOT"
source "$SCRIPT_DIR/lib/production.sh"

# Release deployments pass the candidate image. Standalone maintenance defaults
# to the active release rather than the old bootstrap image.
if [ -z "${BMH_APP_IMAGE:-}" ] && [ -f "$PROJECT_ROOT/.deploy/active" ]; then
    select_active_release
    if [ -z "${BMH_APP_IMAGE:-}" ]; then
        echo "Error: active release metadata has no image; migration aborted." >&2
        exit 1
    fi
fi

# Create backups directory if it doesn't exist
mkdir -p "$BACKUP_DIR"

# Check if DB_ROOT_PASSWORD is set
if [ -z "${DB_ROOT_PASSWORD:-}" ]; then
    echo "❌ Error: DB_ROOT_PASSWORD environment variable is not set"
    echo "Please set it before running migrations:"
    echo "  export DB_ROOT_PASSWORD=\$(aws ssm get-parameter --name /bmh/prod/db-root-password --with-decryption --query Parameter.Value --output text --region \"${AWS_REGION:-YOUR_PARAMETER_STORE_REGION}\")"
    exit 1
fi

# Create backup with timestamp
BACKUP_TIMESTAMP=$(date +'%Y%m%d_%H%M%S')-$$
BACKUP_FILE="${BACKUP_DIR}/backup_before_migration_${BACKUP_TIMESTAMP}.sql"
PARTIAL_BACKUP="${BACKUP_FILE}.partial"
# Only successfully completed dumps become restore candidates.
trap 'rm -f "$PARTIAL_BACKUP"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

echo ""
echo "💾 Creating database backup..."
echo "Backup file: $BACKUP_FILE"

# Check if database container is running
if ! compose -f docker-compose.prod.yml ps db | grep -q "Up"; then
    echo "❌ Error: Database container is not running"
    exit 1
fi

# Create backup using mysqldump
echo "Creating backup (this may take a moment)..."
if ! compose -f docker-compose.prod.yml exec -T db mysqldump \
    -u root \
    -p"${DB_ROOT_PASSWORD}" \
    --single-transaction \
    --routines \
    --triggers \
    bmh_db > "$PARTIAL_BACKUP"; then
    echo "❌ Error: Failed to create backup"
    echo "Please check:"
    echo "  1. Database container is running"
    echo "  2. DB_ROOT_PASSWORD is correct"
    echo "  3. Database 'bmh_db' exists"
    exit 1
fi

if [ ! -s "$PARTIAL_BACKUP" ]; then
    echo "Error: backup is empty; migration aborted." >&2
    exit 1
fi

# No override for an invalid backup: both SSH and automation must stop safely.
if ! grep -q "CREATE TABLE\|INSERT INTO\|-- MySQL dump\|-- Dump" "$PARTIAL_BACKUP"; then
    echo "Error: backup did not contain recognized SQL dump content; migration aborted." >&2
    exit 1
fi

mv "$PARTIAL_BACKUP" "$BACKUP_FILE"
BACKUP_SIZE=$(du -h "$BACKUP_FILE" | cut -f1)
echo "✅ Backup created successfully (Size: $BACKUP_SIZE)"

echo ""
echo "🚀 Running Alembic migrations in a one-off container..."
echo "Logging to: $LOG_FILE"
touch "$LOG_FILE"
chmod 600 "$LOG_FILE"

# Run in one-off container, retaining failure output and the original status.
set +e
compose -f docker-compose.prod.yml run --rm --no-deps \
    -T \
    -e APP_ENV=production \
    -e FLASK_DEBUG=0 \
    web python scripts/init_database.py 2>&1 | tee "$LOG_FILE"

PIPELINE_STATUS=("${PIPESTATUS[@]}")
set -e
EXIT_CODE=${PIPELINE_STATUS[0]}
if [ "$EXIT_CODE" -eq 0 ]; then
    EXIT_CODE=${PIPELINE_STATUS[1]}
fi

if [ $EXIT_CODE -eq 0 ]; then
    echo ""
    # Retain this restore point plus the two newest older dumps. Cleanup only
    # owns our generated SQL files; unrelated backups and partials are untouched.
    retained=1
    while IFS= read -r backup; do
        [ "$backup" != "$BACKUP_FILE" ] || continue
        [ -f "$backup" ] && [ ! -L "$backup" ] || continue
        if [ "$retained" -lt 3 ]; then
            retained=$((retained + 1))
        elif ! rm -- "$backup"; then
            echo "WARNING: could not remove old backup: $backup" >&2
        fi
    done < <(LC_ALL=C ls -1t -- "$BACKUP_DIR"/backup_before_migration_*.sql)

    echo "✅ Migrations completed successfully!"
    echo "Backup retention: keep the newest 3 completed migration backups."
    echo "Log saved to: $LOG_FILE"
    
    echo "📦 Backup saved at: $BACKUP_FILE"
    echo "   (Keep this backup until you verify the migration is working correctly)"
    echo ""
    if [ -f "$PROJECT_ROOT/.deploy/active" ] || [ "${BMH_RELEASE_DEPLOYMENT:-}" = 1 ]; then
        echo "The release manager controls application startup and traffic switching."
        echo "Do not start the legacy Compose web service on an initialized host."
    else
        echo "Start and verify the selected release through ./scripts/deploy_production.sh."
    fi

else
    echo ""
    echo "❌ Migration failed with exit code $EXIT_CODE"
    echo "Check log file: $LOG_FILE"
    echo ""
    echo "Inspect the failed migration and current revision before retrying."
    echo "To inspect using the selected release without starting web:"
    echo "  docker compose -f docker-compose.prod.yml run --rm --no-deps -T web flask --app app.database:create_migration_app db current"
    echo "Application rollback does not undo schema changes. Do not automatically downgrade or restore over live data."
    echo "Backup retained at: $BACKUP_FILE"
    exit $EXIT_CODE
fi
