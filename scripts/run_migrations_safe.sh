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

# Standalone maintenance acquires the same lock as releases/daily backups.
# A deploy may delegate only its own lock to this direct child.
STATE="$PROJECT_ROOT/.deploy"
if [ -L "$STATE" ] || [ -L "$STATE/lock" ] || [ -L "$STATE/lock/pid" ]; then
    echo 'Deployment lock paths must not be symlinks; migration aborted.' >&2
    exit 1
fi
mkdir -p "$STATE"
parent_owner=${BMH_DEPLOY_LOCK_PID:-}
if [ -n "$parent_owner" ]; then
    if [ "$parent_owner" != "$PPID" ] || [ ! -f "$STATE/lock/pid" ] ||
        [ "$(cat "$STATE/lock/pid")" != "$parent_owner" ] || [ -e "$STATE/lock/retain" ]; then
        echo 'Invalid inherited deployment lock; migration aborted.' >&2
        exit 1
    fi
elif ! mkdir "$STATE/lock" 2>/dev/null; then
    echo 'Another backup or deployment owns the lock; migration aborted.' >&2
    exit 1
fi
echo $$ > "$STATE/lock/pid"
finish_migration() {
    local status=$?
    trap - EXIT
    if [ -n "$parent_owner" ]; then
        echo "$parent_owner" > "$STATE/lock/pid"
    else
        release_deployment_lock "$STATE"
    fi
    exit "$status"
}
trap finish_migration EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

container=$(compose -f docker-compose.prod.yml ps -q db)
if [ -z "$container" ] || [[ "$container" = *$'\n'* ]]; then
    echo 'Expected exactly one running database container; migration aborted.' >&2
    exit 1
fi
backup_options=(--container "$container" --kind pre-migration --state-dir "$STATE"
                --lock-owner-pid "$$" --allow-empty-database)
# Local backups remain available only by explicit operator selection.
# All normal manual deployments use the same SSM defaults as the daily command.
case "${BMH_BACKUP_MODE:-s3}" in
    s3)
        # Let the backup command own its defaults, as it does for systemd.
        [ -z "${BMH_BACKUP_PARAMETER_PREFIX:-}" ] || backup_options+=(--parameter-prefix "$BMH_BACKUP_PARAMETER_PREFIX")
        [ -z "${BMH_BACKUP_PARAMETER_PROFILE:-}" ] || backup_options+=(--parameter-profile "$BMH_BACKUP_PARAMETER_PROFILE")
        [ -z "${BMH_BACKUP_PARAMETER_REGION:-}" ] || backup_options+=(--parameter-region "$BMH_BACKUP_PARAMETER_REGION")
        [ -z "${BMH_BACKUP_EXPECTED_BUCKET_OWNER:-}" ] || backup_options+=(--expected-bucket-owner "$BMH_BACKUP_EXPECTED_BUCKET_OWNER")
        ;;
    local) backup_options+=(--local-directory "$BACKUP_DIR") ;;
    *) echo 'BMH_BACKUP_MODE must be s3 or local; migration aborted.' >&2; exit 2 ;;
esac

echo 'Creating and validating the pre-migration backup...'
set +e
python3 "$SCRIPT_DIR/backup_database.py" "${backup_options[@]}"
backup_status=$?
set -e
if [ "$backup_status" -ne 0 ]; then
    if [ "$backup_status" -eq 137 ]; then
        echo 'Backup was killed; inspect container dump processes before retrying.' > "$STATE/lock/retain"
    fi
    exit "$backup_status"
fi
# No fallback after an S3 error: set -e stops before any migration.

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
    echo "✅ Migrations completed successfully!"
    echo "Log saved to: $LOG_FILE"
    echo 'Backup location is reported above. Local backups retain three completed pairs; S3 uses bucket lifecycle retention.'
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
    echo 'The completed backup remains at the location reported above.'
    exit $EXIT_CODE
fi
