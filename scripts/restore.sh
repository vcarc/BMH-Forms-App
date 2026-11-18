#!/usr/bin/env bash
# Restore one backup from S3 into the EMPTY production database.
#
# Run by an operator with the restore profile, never by the server's backup credentials (they cannot read S3).
# The database must have no tables: this script never overwrites data. To restore over a damaged
# database, an operator empties it first, on purpose.
# Usage: AWS_PROFILE=<restore profile> scripts/restore.sh mysql/<kind>/<name>.sql.gz
# Self-contained on purpose: scripts/backup.sh has the same in_database and find_database_container.
# Settings: BMH_BACKUP_BUCKET, BMH_BACKUP_REGION, optional BMH_DB_CONTAINER (otherwise found by Compose labels).
set -euo pipefail

DATABASE=bmh_db
work=''        # temporary directory; global because the exit trap runs after main has returned
container=''   # database container, set by find_database_container and used by in_database

die() { echo "$*" >&2; exit 1; }

usage() {
    echo 'Usage: AWS_PROFILE=<restore profile> scripts/restore.sh mysql/<kind>/<name>.sql.gz' >&2
    exit 2
}

in_database() {
    docker exec -i "$container" sh -c 'MYSQL_PWD=${MYSQL_ROOT_PASSWORD:?Database root password is unavailable} exec "$@"' sh "$@"
}

find_database_container() {
    if [ -n "${BMH_DB_CONTAINER:-}" ]; then
        container=$BMH_DB_CONTAINER
        return
    fi

    local project=${COMPOSE_PROJECT_NAME:-$(basename "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)")}
    # Compose writes the project label in lower case.
    project=$(printf '%s' "$project" | tr '[:upper:]' '[:lower:]')
    container=$(docker ps --quiet \
        --filter "label=com.docker.compose.project=$project" \
        --filter 'label=com.docker.compose.service=db')
    case "$container" in
        '') die "No running database container for Compose project $project." ;;
        *[[:space:]]*) die "More than one database container for Compose project $project." ;;
    esac
}

# Prints the number of tables. Called as tables=$(count_tables) and never inside a condition, so that a
# failing query stops the script (set -e is ignored in a function used as an if condition).
count_tables() {
    in_database mysql --user=root --batch --skip-column-names --execute \
        "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='$DATABASE'"
}

import_dump() {
    # --binary-mode keeps binary session data intact.
    gzip -dc "$1" | in_database mysql --user=root --binary-mode=1 "$DATABASE" ||
        die 'The import failed; the database is partly restored. Empty it before trying again.'
}

main() {
    [ "$#" -eq 1 ] || usage
    local key=$1 tables
    : "${BMH_BACKUP_BUCKET:?}" "${BMH_BACKUP_REGION:?}" "${AWS_PROFILE:?Set AWS_PROFILE to the restore profile.}"
    # Only keys the backup script writes; this also rules out "..". Two shapes: the current
    # bmh-<env>-YYYY-MM-DD-HH-MM-<8 hex>, and the older <date>T<time>Z-<random> of backups already in S3.
    local kinds='(daily|pre-migration|manual)'
    local current="^mysql/$kinds/bmh-(staging|prod)-[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{2}-[0-9]{2}-[a-f0-9]{8}\\.sql\\.gz$"
    local legacy="^mysql/$kinds/[0-9]{8}T[0-9]{6}Z-[a-f0-9]{32}\\.sql\\.gz$"
    [[ "$key" =~ $current || "$key" =~ $legacy ]] || die "Not a backup key: $key"

    find_database_container
    tables=$(count_tables)
    [[ $tables =~ ^[0-9]+$ ]] || die 'Could not count the tables in the database.'
    [ "$tables" -eq 0 ] || die "The database $DATABASE is not empty; nothing was restored."

    work=$(mktemp -d "${TMPDIR:-/tmp}/bmh-restore.XXXXXX")
    trap 'rm -rf "$work"' EXIT

    echo "Downloading s3://$BMH_BACKUP_BUCKET/$key"
    aws --region "$BMH_BACKUP_REGION" s3 cp "s3://$BMH_BACKUP_BUCKET/$key" "$work/dump.sql.gz" --only-show-errors

    # Check the file before touching the database.
    gzip -t "$work/dump.sql.gz" || die 'The downloaded backup is corrupt; nothing was restored.'

    echo "Restoring into $DATABASE."
    import_dump "$work/dump.sql.gz"
    echo 'Restore complete.'
}

main "$@"
