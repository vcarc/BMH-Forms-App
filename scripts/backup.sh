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
# Exit codes: 0 done; 70 stored in S3 but the daily metric could not be published; anything else, nothing usable was stored.
# It takes the host lock (waiting up to 30 minutes for a deploy, a restore or an update) unless the caller, deploy.sh, already holds it.
# Logs in to MySQL as bmh_backup (read-only, see scripts/database-accounts.sh), not as root.
# One AWS profile, bmh-server-<env>: it uploads to S3 (upload only, no read or delete) and publishes the metric.
set -euo pipefail
# shellcheck source=scripts/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
bmh_locate

DATABASE=bmh_db
work=''        # temporary directory; global because the exit trap runs after main has returned
container=''   # database container, set by find_database_container and used by in_database
NAMESPACE=BMH/Backups

usage() {
    echo 'Usage: scripts/backup.sh daily|pre-migration|manual' >&2
    exit 2
}

# Run a MySQL client in the database container as the backup account: its option file is a Compose secret (mounted by docker-compose.prod.yml,
# created by scripts/database-accounts.sh), so the password is never in a process list or in this script.
in_database() {
    local command=$1
    shift
    if docker exec "$container" test -r /run/secrets/mysql_backup_cnf; then
        docker exec "$container" "$command" --defaults-extra-file=/run/secrets/mysql_backup_cnf "$@"
    else
        # Only for a container that predates the password files (the deploy that first introduces them backs up before it recreates the database):
        # the root password of that container's own environment, as before. Remove once no such container can exist.
        docker exec "$container" sh -c 'MYSQL_PWD=${MYSQL_ROOT_PASSWORD:?Database root password is unavailable} exec "$@"' sh "$command" --user=root "$@"
    fi
}

find_database_container() {
    if [ -n "${BMH_DB_CONTAINER:-}" ]; then
        container=$BMH_DB_CONTAINER
        return
    fi

    local project
    project=$(bmh_project)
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
    in_database mysql --batch --skip-column-names --execute \
        "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='$DATABASE'"
}

# --single-transaction gives a consistent dump only for transactional tables. A table of another engine (MyISAM, say, if a migration ever created one) could
# be dumped halfway through a change, and the backup would look complete: refuse to make one rather than store it as good.
require_transactional_tables() {
    local others
    others=$(in_database mysql --batch --skip-column-names --execute \
        "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='$DATABASE' AND table_type='BASE TABLE' AND engine <> 'InnoDB'")
    [[ $others =~ ^[0-9]+$ ]] || die 'Could not check the storage engines of the tables; nothing was uploaded.'
    [ "$others" -eq 0 ] || die "$others table(s) of $DATABASE do not use InnoDB, so a single-transaction dump would not be consistent; nothing was uploaded. Convert them to InnoDB."
}

dump_database() {
    # pipefail makes a failing mysqldump fail the whole line; a truncated file is never uploaded.
    # --skip-masking-policies: MySQL 9.7 would also dump masking policies, which needs access to MySQL's own tables; this application has none.
    in_database mysqldump \
        --single-transaction --quick --routines --triggers --events \
        --hex-blob --no-tablespaces --set-gtid-purged=OFF --skip-masking-policies --default-character-set=utf8mb4 \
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
    aws --profile "bmh-server-$BMH_ENVIRONMENT" --region "$BMH_BACKUP_REGION" s3 cp "$1" "s3://$BMH_BACKUP_BUCKET/$2" \
        --sse AES256 --checksum-algorithm SHA256 --only-show-errors
}

# One alarm watches BackupHealthy and fires when no value arrives for a day, so only a
# verified, uploaded daily backup may publish it.
publish_success() {
    aws --profile "bmh-server-$BMH_ENVIRONMENT" --region "$BMH_BACKUP_METRIC_REGION" cloudwatch put-metric-data \
        --namespace "$NAMESPACE" --metric-name BackupHealthy --unit Count --value 1 \
        --dimensions "Environment=$BMH_ENVIRONMENT,Server=$BMH_BACKUP_SERVER"
}

# The backup is already in S3 when this runs: three tries for a passing CloudWatch error. BMH_METRIC_RETRY_DELAY only exists so the tests need not wait.
publish_metric() {
    local attempt
    for attempt in 1 2 3; do
        publish_success && return 0
        [ "$attempt" -eq 3 ] || sleep "${BMH_METRIC_RETRY_DELAY:-20}"
    done
    return 1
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

    # The dump must not run while a deploy migrates the database or a restore fills it.
    acquire_host_lock 1800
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

    require_transactional_tables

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
        # Exit 70 is not the backup failing: the unit does not restart on it (RestartPreventExitStatus), so a stored backup is not dumped again.
        # Without the metric the backup alarm fires, which is the right signal for a broken metric path.
        publish_metric || {
            echo "The backup is stored at s3://$BMH_BACKUP_BUCKET/$key but the BackupHealthy metric could not be published." >&2
            exit 70
        }
    fi
    echo 'Backup complete.'
}

main "$@"
