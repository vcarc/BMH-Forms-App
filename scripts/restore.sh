#!/usr/bin/env bash
# Restore one dump into the EMPTY production database: a backup from S3, or a local file.
#
# Run on the server by an operator, as the user that owns .deploy (it takes the deploy lock there), never by the
# server's backup credentials (they cannot read S3).
# The database must have no tables and no web, scheduler or phpMyAdmin container may be running: this script never overwrites data. To restore over a damaged
# database, an operator empties it first, on purpose.
# Usage: AWS_PROFILE=<restore profile> scripts/restore.sh mysql/<kind>/<name>.sql.gz   (S3 key; needs
#        BMH_BACKUP_BUCKET and BMH_BACKUP_REGION too)
#        scripts/restore.sh /full/path/dump.sql.gz   (a local file, read in place; no AWS needed)
# Optional BMH_DB_CONTAINER, otherwise the container is found by Compose labels.
# Self-contained on purpose: scripts/backup.sh has the same in_database and find_database_container.
#
# Moving the data from another server (patient data: keep the dump private and delete it afterwards):
#   1. Freeze writes on the old site, then stream a dump (or download a backup key instead):
#        ssh <old> '<mysqldump bmh_db --single-transaction ... | gzip>' | ssh <new> 'umask 077; cat > /var/tmp/bmh-move.sql.gz'
#   2. Stop the app:  docker compose -f docker-compose.prod.yml --env-file versions.env --env-file .env stop web scheduler phpmyadmin
#   3. Empty the database as MySQL root:  DROP DATABASE bmh_db; CREATE DATABASE bmh_db   (the grants survive)
#   4. scripts/restore.sh /var/tmp/bmh-move.sql.gz
#   5. bash scripts/deploy.sh <image> --maintenance   (web is stopped, so it takes the maintenance path: backs up the
#      moved data, migrates an older schema, starts the app)
#   6. Delete /var/tmp/bmh-move.sql.gz.
set -euo pipefail

DATABASE=bmh_db
work=''        # temporary directory of an S3 download; global because the exit trap runs after main has returned
container=''   # database container, set by find_database_container and used by in_database

die() { echo "$*" >&2; exit 1; }

usage() {
    echo 'Usage: AWS_PROFILE=<restore profile> scripts/restore.sh mysql/<kind>/<name>.sql.gz' >&2
    echo '       scripts/restore.sh /full/path/dump.sql.gz' >&2
    exit 2
}

# Run a MySQL client in the database container as root: its option file is a Compose secret (docker-compose.prod.yml), so the password is never
# in a process list. A restore creates tables, triggers, routines and events, which the read-only backup account cannot.
in_database() {
    local command=$1
    shift
    docker exec -i "$container" "$command" --defaults-extra-file=/run/secrets/mysql_root_cnf "$@"
}

# Compose writes the project label in lower case.
compose_project() {
    local project=${COMPOSE_PROJECT_NAME:-$(basename "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)")}
    printf '%s' "$project" | tr '[:upper:]' '[:lower:]'
}

find_database_container() {
    if [ -n "${BMH_DB_CONTAINER:-}" ]; then
        container=$BMH_DB_CONTAINER
        return
    fi

    local project
    project=$(compose_project)
    container=$(docker ps --quiet \
        --filter "label=com.docker.compose.project=$project" \
        --filter 'label=com.docker.compose.service=db')
    case "$container" in
        '') die "No running database container for Compose project $project." ;;
        *[[:space:]]*) die "More than one database container for Compose project $project." ;;
    esac
}

# Everything that writes to the database: every web container (replicas, a candidate of a rolling deploy and one-off
# `compose run web` commands such as create_admin all carry the web label), the scheduler, and phpMyAdmin.
# A restore into a database somebody else is writing would mix their rows into it.
refuse_while_the_application_runs() {
    local project running
    project=$(compose_project)
    running=$(docker ps --filter "label=com.docker.compose.project=$project" --format '{{.Label "com.docker.compose.service"}}' |
        grep -xE 'web|scheduler|phpmyadmin' | sort -u | paste -sd, -) || true
    [ -z "$running" ] || die "Stop the application first: still running: $running. (docker compose stop web scheduler phpmyadmin)"
}

# Prints the number of tables. Called as tables=$(count_tables) and never inside a condition, so that a
# failing query stops the script (set -e is ignored in a function used as an if condition).
count_tables() {
    in_database mysql --batch --skip-column-names --execute \
        "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='$DATABASE'"
}

# One pass, three checks: a complete gzip stream, at least one table, mysqldump's own completion line. A USE or
# CREATE DATABASE line (a --databases dump) would import into another schema than $DATABASE. awk reads to the
# end, so pipefail sees no early close.
check_dump() {
    gzip -dc "$1" | awk '
        /^CREATE TABLE/ { tables++ }
        /^-- Dump completed/ { completed = 1 }
        /^USE / || /^CREATE DATABASE/ { other_database = 1 }
        END { exit !(tables > 0 && completed && !other_database) }
    ' || die "The dump is corrupt, incomplete or not a dump of $DATABASE alone (it needs a table, the final \"-- Dump completed\" line, and no USE or CREATE DATABASE line: dump with mysqldump $DATABASE, not --databases). Nothing was restored."
}

import_dump() {
    # --binary-mode keeps binary session data intact.
    gzip -dc "$1" | in_database mysql --binary-mode=1 "$DATABASE" ||
        die 'The import failed; the database is partly restored. Empty it before trying again.'
}

# Only keys the backup script writes; this also rules out "..". Two shapes: the current
# bmh-<env>-YYYY-MM-DD-HH-MM-<8 hex>, and the older <date>T<time>Z-<random> of backups already in S3.
check_key() {
    local kinds='(daily|pre-migration|manual)'
    local current="^mysql/$kinds/bmh-(staging|prod)-[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{2}-[0-9]{2}-[a-f0-9]{8}\\.sql\\.gz$"
    local legacy="^mysql/$kinds/[0-9]{8}T[0-9]{6}Z-[a-f0-9]{32}\\.sql\\.gz$"
    [[ "$1" =~ $current || "$1" =~ $legacy ]] || die "Not a backup key: $1"
}

main() {
    [ "$#" -eq 1 ] || usage
    local source=$1 dump tables state

    # An S3 key never starts with a slash, so a leading slash means a local file.
    case "$source" in
        /*.sql.gz) { [ -f "$source" ] && [ -r "$source" ]; } || die "Cannot read the dump file: $source"
                   dump=$source ;;
        /*) die "A local dump must end in .sql.gz: $source" ;;
        *) check_key "$source"
           : "${BMH_BACKUP_BUCKET:?}" "${BMH_BACKUP_REGION:?}" "${AWS_PROFILE:?Set AWS_PROFILE to the restore profile.}" ;;
    esac

    # The lock deploy.sh and the daily backup hold: a deploy during a restore would migrate a half-restored database.
    state=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/.deploy
    mkdir -p "$state"
    exec 9> "$state/deploy.lock"
    local lock_status=0
    flock -n 9 || lock_status=$?
    case "$lock_status" in
        0) ;;
        1) die 'A deploy or backup is running: wait and try again.' ;;
        *) die "Could not take the deploy lock (flock exit status $lock_status). Is flock installed?" ;;
    esac

    refuse_while_the_application_runs
    find_database_container
    tables=$(count_tables)
    [[ $tables =~ ^[0-9]+$ ]] || die 'Could not count the tables in the database.'
    [ "$tables" -eq 0 ] || die "The database $DATABASE is not empty; nothing was restored."

    if [ -z "${dump:-}" ]; then
        work=$(mktemp -d "${TMPDIR:-/tmp}/bmh-restore.XXXXXX")
        trap 'rm -rf "$work"' EXIT
        dump=$work/dump.sql.gz
        echo "Downloading s3://$BMH_BACKUP_BUCKET/$source"
        aws --region "$BMH_BACKUP_REGION" s3 cp "s3://$BMH_BACKUP_BUCKET/$source" "$dump" --only-show-errors
    fi

    # Check the file before touching the database.
    check_dump "$dump"

    echo "Restoring into $DATABASE."
    import_dump "$dump"
    echo 'Restore complete.'
}

main "$@"
