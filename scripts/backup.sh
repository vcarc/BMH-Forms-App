#!/usr/bin/env bash
# Back up the production MySQL database to S3.
#
# main() at the bottom is the whole procedure: dump, verify, upload, and (daily only) report success.
# Usage: scripts/backup.sh daily|pre-migration|manual
#
# Settings come from the environment (systemd reads .deploy/environment; Ansible writes it):
#   BMH_ENVIRONMENT                  prod or staging
#   BMH_BACKUP_BUCKET, BMH_BACKUP_REGION   where the backups go
#   BMH_BACKUP_SERVER, BMH_BACKUP_METRIC_REGION   only for daily: the CloudWatch dimension and region
#   BMH_DB_CONTAINER                 optional; otherwise found by Compose labels
# The S3 key is mysql/<kind>/bmh-<env>-YYYY-MM-DD-HH-MM-<8 hex>.sql.gz; the time is always UTC (see main).
# Self-contained on purpose: scripts/restore.sh has the same in_database and find_database_container.
# Two AWS profiles, because the backup writer may only upload objects and cannot publish metrics:
#   bmh-backup-<env> uploads to S3, bmh-app-<env> publishes the metric.
set -euo pipefail

DATABASE=bmh_db
work=''        # temporary directory; global because the exit trap runs after main has returned
container=''   # database container, set by find_database_container and used by in_database
NAMESPACE=BMH/Backups

die() { echo "$*" >&2; exit 1; }

usage() {
    echo 'Usage: scripts/backup.sh daily|pre-migration|manual' >&2
    exit 2
}

# Run a command inside the database container with the root password from the container's own
# environment, so the password never appears in a process list or in this script.
in_database() {
    docker exec "$container" sh -c 'MYSQL_PWD=${MYSQL_ROOT_PASSWORD:?Database root password is unavailable} exec "$@"' sh "$@"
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
    # Exactly one: an empty answer means MySQL is down, two would mean guessing which to dump.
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

dump_database() {
    # pipefail makes a failing mysqldump fail the whole line; a truncated file is never uploaded.
    in_database mysqldump --user=root \
        --single-transaction --quick --routines --triggers --events \
        --hex-blob --no-tablespaces --set-gtid-purged=OFF --default-character-set=utf8mb4 \
        "$DATABASE" | gzip -1 > "$1"
}

# A dump is usable only if it is a complete gzip stream, has a table and ends with mysqldump's own
# completion line. One gzip -dc pass checks all three; awk reads to the end, so pipefail sees no early close.
verify_dump() {
    gzip -dc "$1" | awk '
        /^CREATE TABLE/ { tables++ }
        /^-- Dump completed/ { completed = 1 }
        END { exit !(tables > 0 && completed) }
    ' || die 'The dump is corrupt or incomplete; nothing was uploaded.'
}

upload() {
    aws --profile "bmh-backup-$BMH_ENVIRONMENT" --region "$BMH_BACKUP_REGION" s3 cp "$1" "s3://$BMH_BACKUP_BUCKET/$2" \
        --sse AES256 --checksum-algorithm SHA256 --only-show-errors
}

# One alarm watches BackupHealthy and fires when no value arrives for a day, so only a
# verified, uploaded daily backup may publish it.
publish_success() {
    aws --profile "bmh-app-$BMH_ENVIRONMENT" --region "$BMH_BACKUP_METRIC_REGION" cloudwatch put-metric-data \
        --namespace "$NAMESPACE" --metric-name BackupHealthy --unit Count --value 1 \
        --dimensions "Environment=$BMH_ENVIRONMENT,Server=$BMH_BACKUP_SERVER"
}

main() {
    [ "$#" -eq 1 ] || usage
    local kind=$1 key tables
    case "$kind" in daily|pre-migration|manual) ;; *) usage ;; esac
    : "${BMH_ENVIRONMENT:?}" "${BMH_BACKUP_BUCKET:?}" "${BMH_BACKUP_REGION:?}"
    case "$BMH_ENVIRONMENT" in prod|staging) ;; *) die "BMH_ENVIRONMENT must be prod or staging, not $BMH_ENVIRONMENT." ;; esac
    # Check before dumping: a daily backup that cannot report success would only be found out a day later.
    if [ "$kind" = daily ]; then
        : "${BMH_BACKUP_SERVER:?}" "${BMH_BACKUP_METRIC_REGION:?}"
    fi

    find_database_container

    # A first deploy has nothing to protect; the migration may create the schema.
    if [ "$kind" = pre-migration ]; then
        tables=$(count_tables)
        [[ $tables =~ ^[0-9]+$ ]] || die 'Could not count the tables in the database.'
        if [ "$tables" -eq 0 ]; then
            echo 'The database has no tables; no backup needed.'
            return
        fi
    fi

    work=$(mktemp -d "${TMPDIR:-/tmp}/bmh-backup.XXXXXX")
    trap 'rm -rf "$work"' EXIT
    # Named like the AWS resources: bmh-<env>-YYYY-MM-DD-HH-MM-<8 hex>, hyphens only. The time is always UTC
    # (date -u), whatever the server's timezone. The random part is a safeguard, not decoration: this profile
    # can upload but not read, and an upload to an existing key replaces that object. Unguessable names mean a
    # leaked key cannot overwrite past backups, and a rerun in the same minute cannot replace a clean dump.
    key="mysql/$kind/bmh-$BMH_ENVIRONMENT-$(date -u +%Y-%m-%d-%H-%M)-$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n').sql.gz"

    echo "Dumping $DATABASE."
    dump_database "$work/dump.sql.gz"

    echo 'Verifying the dump.'
    verify_dump "$work/dump.sql.gz"

    echo "Uploading to s3://$BMH_BACKUP_BUCKET/$key"
    upload "$work/dump.sql.gz" "$key"

    if [ "$kind" = daily ]; then
        publish_success
    fi
    echo 'Backup complete.'
}

main "$@"
