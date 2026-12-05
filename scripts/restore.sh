#!/usr/bin/env bash
# Restore one dump into the EMPTY production database: a backup from S3, or a local file.
#
# Run on the server by an operator, as the deployment user (the one in the docker group), never by the server's backup credentials (they cannot read S3).
# The database must have no tables: this script never overwrites data. To restore over a damaged database, an operator empties it first, on purpose.
# The restore is an explicit maintenance window, in three commands; the existing maintenance page (Nginx answers 503 while the web service is stopped) is
# what visitors see throughout:
#   1. scripts/restore.sh maintenance-on     takes the host lock, writes .deploy/restore-in-progress and stops web, scheduler and phpMyAdmin.
#                                            No deploy (it refuses while the marker exists), backup-triggered start or timer brings the application back.
#   2. Empty the database as MySQL root:  DROP DATABASE bmh_db; CREATE DATABASE bmh_db   (the grants survive)
#      scripts/restore.sh KEY|/full/path/dump.sql.gz
#                                            needs the marker and no running writer; refuses a database that has tables. If the import fails,
#                                            the database is partly restored and the application STAYS stopped: empty it and restore again.
#   3. bash scripts/deploy.sh <image> --maintenance
#                                            starts the application: it backs up the restored data, migrates an older schema, checks, and only
#                                            then removes the marker. (Aborting before step 2 is the same command.)
# Usage: AWS_PROFILE=<restore profile> scripts/restore.sh mysql/<kind>/<name>.sql.gz   (S3 key; needs BMH_BACKUP_BUCKET and BMH_BACKUP_REGION too)
#        scripts/restore.sh /full/path/dump.sql.gz   (a local file, read in place; no AWS needed)
#        scripts/restore.sh maintenance-on
# Optional BMH_DB_CONTAINER, otherwise the container is found by Compose labels. Logs in to MySQL as root through the container's option file.
#
# Moving the data from another server (patient data: keep the dump private and delete it afterwards):
#   Freeze writes on the old site, stream a dump (or download a backup key instead) to /var/tmp/bmh-move.sql.gz with umask 077, run the three
#   steps above with that file, and delete it afterwards.
set -euo pipefail
# shellcheck source=scripts/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
bmh_locate

DATABASE=bmh_db
work=''        # temporary directory of an S3 download; global because the exit trap runs after main has returned
container=''   # database container, set by find_database_container and used by in_database

usage() {
    echo 'Usage: scripts/restore.sh maintenance-on' >&2
    echo '       AWS_PROFILE=<restore profile> scripts/restore.sh mysql/<kind>/<name>.sql.gz' >&2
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
    project=$(bmh_project)
    running=$(docker ps --filter "label=com.docker.compose.project=$project" --format '{{.Label "com.docker.compose.service"}}' |
        grep -xE 'web|scheduler|phpmyadmin' | sort -u | paste -sd, -) || true
    [ -z "$running" ] || die "The application is still running ($running): run scripts/restore.sh maintenance-on first."
}

# Maintenance entry. The marker comes first, so nothing can start the application again between the lock and the stop; it is removed only by a
# successful deploy --maintenance, never by this script, so a failed restore or validation keeps the maintenance page up.
enter_maintenance() {
    acquire_host_lock 0
    [ -f "$ROOT/.env" ] || die 'Missing .env: the server is not configured. Run the Configure step first.'
    bmh_compose_files
    DOMAIN=$(bmh_read_domain)
    [ -n "$DOMAIN" ] || die 'DOMAIN is missing from .env.'
    mkdir -p "$STATE"
    # What a failure while closing must put back: nothing has been stopped yet, so the routing and the marker as they were keep the state truthful.
    local previous_route had_marker=false
    previous_route=$(cat "$STATE/routing/web.conf" 2>/dev/null || true)
    if [ -e "$STATE/restore-in-progress" ]; then had_marker=true; fi
    : > "$STATE/restore-in-progress"
    # The site is closed for real before anything stops: the route is loaded into Nginx and a request proves it serves the maintenance page. Stopping the
    # containers and writing the file would leave Nginx on whatever address it resolved earlier.
    echo 'Closing the site: loading the maintenance route into Nginx and checking that the maintenance page answers.'
    if ! bmh_apply_maintenance_route; then
        if bmh_restore_route "$previous_route"; then
            [ "$had_marker" = true ] || rm -f "$STATE/restore-in-progress"
            die 'Nginx could not be switched to the maintenance page, or it did not answer with it. Nothing was stopped. Previous routing restored and Nginx reloaded; public HTTP recovery was not verified. Inspect: scripts/compose.sh exec nginx nginx -t; curl -sI https://<domain>/login; then run this command again.'
        fi
        die 'Nginx could not be switched to the maintenance page, or it did not answer with it, and the previous routing could not be restored and loaded. Nothing was stopped. The restore marker stays, so no deploy will start, and what Nginx serves is unknown. Inspect: cat .deploy/routing/web.conf; scripts/compose.sh exec nginx nginx -t; then run this command again.'
    fi
    echo 'Stopping the application: visitors see the maintenance page until deploy.sh --maintenance starts it again.'
    dc stop web scheduler phpmyadmin
    refuse_while_the_application_runs
    echo 'Maintenance is on. Empty the database on purpose, then run scripts/restore.sh with the backup, then deploy.sh IMAGE --maintenance.'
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
        die 'The import failed; the database is partly restored and the application stays stopped (maintenance is still on). Empty the database and restore again.'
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
    if [ "$1" = maintenance-on ]; then
        enter_maintenance
        return
    fi
    local source=$1 dump tables

    # An S3 key never starts with a slash, so a leading slash means a local file.
    case "$source" in
        /*.sql.gz) { [ -f "$source" ] && [ -r "$source" ]; } || die "Cannot read the dump file: $source"
                   dump=$source ;;
        /*) die "A local dump must end in .sql.gz: $source" ;;
        *) check_key "$source"
           : "${BMH_BACKUP_BUCKET:?}" "${BMH_BACKUP_REGION:?}" "${AWS_PROFILE:?Set AWS_PROFILE to the restore profile.}" ;;
    esac

    # The host lock deploy.sh and the daily backup take: a deploy during a restore would migrate a half-restored database.
    acquire_host_lock 0
    [ -e "$STATE/restore-in-progress" ] || die 'Run scripts/restore.sh maintenance-on first: a restore needs the application stopped on purpose.'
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
    echo 'Restore complete. The application is still stopped: run  bash scripts/deploy.sh <image> --maintenance  to check, migrate and start it.'
}

main "$@"
