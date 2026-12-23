#!/usr/bin/env bash
# Deploy one application image to this server. A rollback is the same command with an older image.
#
# main() at the bottom is the whole procedure. The new release is installed one of two ways:
#   deploy_rolling                 a new web container starts beside the old one; no downtime.
#   deploy_with_maintenance_page   the application stops while MySQL/Redis change or a migration runs. The site is closed first (the maintenance route is loaded
#                                  into Nginx and proven by a request), the new web container starts while visitors still get the maintenance page, and only a
#                                  verified switch reopens it.
# On failure, recover_from_failure cleans up what the reached phase left half done and says what to do next.
# The release folder (RELEASE) holds this script and the Compose file; ROOT holds the state every release shares; see scripts/lib.sh.
# The whole run is one critical section under the host lock, including the pre-migration backup, the migration, the rollback and the retention
# of old releases; `current` is switched to this release only after the new release answers over HTTPS.
# Usage: bash scripts/deploy.sh IMAGE [--maintenance]   (see usage below)
set -euo pipefail
# shellcheck source=scripts/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

# Shared state. Each variable is set by the function named on its line and read by later steps and by recovery.
RELEASE='' ROOT='' STATE='' DOMAIN=''         # bmh_locate (lib.sh), prepare_environment
image='' maintenance=false                    # parse_arguments
release='' compose_config=''                  # prepare_images
old_web=''                                    # check_server_is_ready: the running web container, if any
db_hash_before='' redis_hash_before=''        # detect_data_service_changes
db_revision_before='' redis_revision_before='' # detect_data_service_changes
db_changed=false redis_changed=false          # detect_data_service_changes
db_mounts=''                                  # update_data_services: what the MySQL container mounted before it was replaced
restart_off_id='' restart_off_policy=''       # settle_failed_db: the container whose restart is off, and its policy
pending=false                                 # check_schema: a migration must run
old_scheduler='' old_pma='' old_image='' old_nginx_image='' web_before=''   # main, before the application is touched
candidate=''                                  # the recipes: the new web container
path=''                                       # rolling or maintenance; empty means nothing was replaced
previous_route=''                             # deploy_with_maintenance_page: the routing file as it was before the site was closed
app_stopped_message=''                        # recover_from_failure: what the operator is told when the application stays stopped
phase=preparing                               # how far the deploy got; see recover_from_failure
# CD reads this marker when a deploy fails: only a release that already took traffic needs to be rolled back by CD. It is written once a request has shown
# that Nginx serves the new release (or, when Nginx is not running yet, once Nginx will start on it), never earlier.
MARKER=new-release-live

# ---- Setup ----
heading() { printf '\n== %s ==\n' "$1"; }

usage() {
    cat <<'EOF'
Usage: bash scripts/deploy.sh IMAGE [--maintenance]

  IMAGE          Registry image to deploy (@sha256 digest or tag). The proxy image comes from BMH_NGINX_IMAGE.
  --maintenance  Manual: stop the application, back up, migrate, start. Allows a risky migration.

Rollback: run this script with an older image.
EOF
}

parse_arguments() {
    local argument
    for argument in "$@"; do
        case "$argument" in
            --help|-h) usage; exit 0 ;;
            --maintenance) maintenance=true ;;
            -*) echo "Unknown option: $argument" >&2; usage >&2; exit 2 ;;
            *) [ -z "$image" ] || { usage >&2; exit 2; }; image=$argument ;;
        esac
    done
    [ -n "$image" ] || { usage >&2; exit 2; }
}

prepare_environment() {
    # A dropped SSH session must not kill a deploy half way.
    trap '' HUP PIPE
    bmh_locate
    cd "$ROOT"
    [ -f .env ] || die 'Missing .env: the server is not configured. Run the Configure step first.'
    # One deploy at a time, and none beside a backup, a restore, a certificate publication or the weekly update.
    acquire_host_lock 0
    mkdir -p "$STATE/routing" "$STATE/assets"
    chmod 755 "$STATE/routing" "$STATE/assets"
    # Nginx includes this file: it exists before Nginx first starts, and names the web service until a deploy names a container.
    if [ ! -f "$STATE/routing/web.conf" ]; then
        printf 'server web:5000;\n' > "$STATE/routing/web.conf.new"
        chmod 644 "$STATE/routing/web.conf.new"
        mv "$STATE/routing/web.conf.new" "$STATE/routing/web.conf"
    fi
    bmh_compose_files
    DOMAIN=$(bmh_read_domain)
    [ -n "$DOMAIN" ] || die 'DOMAIN is missing from .env.'
    # A restore that did not finish leaves the application stopped on purpose: only the documented --maintenance deploy continues it.
    if [ -e "$STATE/restore-in-progress" ] && [ "$maintenance" != true ]; then
        die 'A database restore did not finish (.deploy/restore-in-progress): the application stays stopped. Check the database, then run: scripts/deploy.sh IMAGE --maintenance'
    fi
}

# ---- Docker and Compose queries ----
wait_healthy() {
    local container=$1 status='' waited
    for ((waited = 0; waited < ${BMH_READY_TIMEOUT:-180}; waited += 2)); do
        status=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}nocheck-{{.State.Status}}{{end}}' "$container") || return 1
        case "$status" in
            healthy) return 0 ;;
            # No healthcheck defined: a container that stays running for a moment counts as ready.
            nocheck-running)
                sleep 2
                [ "$(docker inspect -f '{{.State.Status}}' "$container")" = running ] && return 0
                break ;;
            unhealthy|exited|dead|nocheck-exited|nocheck-dead) break ;;
        esac
        sleep 2
    done
    echo "Container $container did not become healthy (last state: ${status:-unknown})." >&2
    return 1
}

# The release ID is the namespace of the image's static assets.
image_release() {
    local version
    version=$(docker image inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$1" | sed -n 's/^STATIC_FILE_VERSION=//p') || return 1
    if ! [[ "$version" =~ ^[a-z0-9][a-z0-9_.-]*$ ]] || [ "$version" = dev ]; then
        echo "Image $1 has no release ID; build with --build-arg BMH_VERSION=<commit>." >&2
        return 1
    fi
    printf '%s\n' "$version"
}

# Image Compose will use for a service, and the one its running container uses.
planned_image() { printf '%s\n' "$compose_config" | awk -v s="$1:" '/^  [^ ]/ {on = ($1 == s)} on && $1 == "image:" {print $2}'; }

health() { docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$1" 2>/dev/null || true; }

# Docker keeps the last health on a container that has exited: alive means running and healthy.
alive() {
    [ -n "$1" ] && [ "$(docker inspect -f '{{.State.Status}}' "$1" 2>/dev/null)" = running ] && [ "$(health "$1")" = healthy ]
}

running_image() { local c; c=$(dc ps -q "$1"); [ -z "$c" ] || docker inspect -f '{{.Config.Image}}' "$c"; }

# Compose labels each container with the hash of its whole service definition; `config --hash` computes the
# same for the definition on disk, so they are equal exactly when `up` would keep the container. The environment
# is part of it, and so is the revision of the mounted password and ACL files (the io.bmh.* labels): a rotated
# secret is a change. MySQL's own accounts are changed by database-accounts.sh before anything is recreated.
# Fails (status 1) when Compose cannot say: callers must stop the deploy, never read that as "changed".
planned_hash() {
    local hash
    hash=$(dc config --hash="$1" | awk -v s="$1" '$1 == s {print $2}') || return 1
    [ -n "$hash" ] || return 1
    printf '%s\n' "$hash"
}

# Empty when the service has no container; fails when Compose or Docker cannot answer (never read as "no container").
running_hash() { local c; c=$(dc ps -q "$1") || return 1; [ -z "$c" ] || docker inspect -f '{{index .Config.Labels "com.docker.compose.config-hash"}}' "$c"; }

# $1 service, $2 hash of the running container, $3 hash of the definition on disk (both known).
# True when the running container no longer matches its definition; says why.
data_service_changed() {
    [ -n "$2" ] && [ -n "$3" ] && [ "$2" != "$3" ] || return 1
    if [ "$(running_image "$1")" != "$(planned_image "$1")" ]; then
        echo "$1: the image changed ($(running_image "$1") to $(planned_image "$1"))."
    else
        echo "$1: the configuration changed (same image)."
    fi
}

# The revision of the password files a container was created with; empty before configuration revisions.
revision_of() {
    local c
    c=$(dc ps -a -q "$1") || return 1
    [ -z "$c" ] || docker inspect -f '{{index .Config.Labels "io.bmh.config-revision"}}' "$c"
}

# Compose with the definition that was running before this deploy: the active release's Compose file and versions.env (a release folder never
# changes), with the revisions the data containers were created with. Before configuration revisions that file reads the unnamed password files.
previous_dc() {
    local release_before=$ROOT/current
    [ -f "$release_before/docker-compose.prod.yml" ] || release_before=$RELEASE
    local files=$release_before/docker-compose.prod.yml${COMPOSE_FILE#"$RELEASE/docker-compose.prod.yml"}
    # dc (lib.sh) reads the release folder from RELEASE.
    local RELEASE=$release_before
    COMPOSE_FILE=$files BMH_RELEASE_DIR=$release_before DB_CONFIG_REVISION=$db_revision_before REDIS_CONFIG_REVISION=$redis_revision_before dc "$@"
}

previous_hash() { previous_dc config --hash="$1" | awk -v s="$1" '$1 == s {print $2}'; }

# MySQL series of an image reference: mysql:9.7.4@sha256:... and mysql:9.7.4.1@sha256:... give 9.7. Prints nothing for any other form
# (mysql:latest, mysql:8, a digest alone): an unknown series is never "the same".
mysql_series() {
    [[ "$1" =~ ^mysql:([0-9]+\.[0-9]+)(\.[0-9]+){0,2}(@sha256:[0-9a-f]+)?$ ]] && printf '%s\n' "${BASH_REMATCH[1]}"
    return 0
}

# ---- Nginx routing ----
# worker_pids, reload_nginx and drain_nginx (and the proof that the maintenance page is served) are in lib.sh: restore.sh closes the site the same way.

# Nginx's upstream names one web container. A container that Docker restarts can get another address, so Nginx looks the name up again (`resolve`, in Docker's
# DNS) instead of keeping the address it found when it loaded its configuration. The shared zone is what `resolve` needs.
# Each step is checked: called from a condition (a rollback), set -e does not apply, and a failed write must not let a reload load the old file as if it were new.
write_upstream() {
    {
        printf 'resolver 127.0.0.11 valid=5s ipv6=off;\nresolver_timeout 5s;\nzone flask_app 64k;\n'
        printf '%s\n' "$@"
    } > "$STATE/routing/web.conf.new" &&
        chmod 644 "$STATE/routing/web.conf.new" &&
        mv "$STATE/routing/web.conf.new" "$STATE/routing/web.conf" || return 1
}

upstream_server() {
    local name
    name=$(docker inspect -f '{{.Name}}' "$1") || return 1
    name=${name#/}
    [[ "$name" =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*$ ]] || return 1
    printf 'server %s:5000 resolve' "$name"
}

select_upstream() {
    local server
    server=$(upstream_server "$1") || return 1
    write_upstream "$server;"
}

# A reload keeps the addresses of the names Nginx already knows; a new name has none until its first lookup, and requests in that moment would get an error page.
# So the new container is first listed as `down`: Nginx looks it up and sends it nothing, and the old one keeps serving.
introduce_upstream() {
    local server current
    server=$(upstream_server "$1") || return 1
    current=$(grep '^server ' "$STATE/routing/web.conf" | grep -v ' down;$') || return 1
    write_upstream "$current" "$server down;"
    reload_nginx || return 1
    sleep 2
}

# ---- Pre-flight: nothing running is changed ----
prepare_images() {
    heading 'Preparing the images'
    if [ -z "${BMH_NGINX_IMAGE:-}" ]; then
        BMH_NGINX_IMAGE=$(running_image nginx)
        [ -n "$BMH_NGINX_IMAGE" ] || die 'BMH_NGINX_IMAGE is not set and no nginx container is running to copy it from.'
        export BMH_NGINX_IMAGE
    fi
    if ! docker image inspect "$image" >/dev/null 2>&1; then
        local free
        free=$(df -Pm . | awk 'NR==2 {print $4}')
        [ "${free:-0}" -ge "${BMH_MIN_FREE_MB:-3072}" ] || die "Only ${free:-0} MB free; at least ${BMH_MIN_FREE_MB:-3072} MB are needed to pull the image."
        docker pull "$image"
    fi
    docker image inspect "$BMH_NGINX_IMAGE" >/dev/null 2>&1 || docker pull "$BMH_NGINX_IMAGE"
    release=$(image_release "$image")
    compose_config=$(dc config)
    echo "Deploying $image (release $release)"
}

check_server_is_ready() {
    heading 'Checking the server'
    old_web=$(dc ps -q web)
    if [ "$(printf '%s\n' "$old_web" | grep -c .)" -gt 1 ]; then
        die 'More than one web container is running; inspect "scripts/compose.sh ps" first.'
    fi
    # The certificate belongs to Ansible and scripts/renew-certificate.sh: one bundle (chain and key) in nginx/tls, which Certbot's
    # container (root) may have written, so it is only tested for, never read, here.
    if [ ! -e nginx/tls/bundle.pem ]; then
        die 'No certificate for Nginx (nginx/tls/bundle.pem): run the deploy playbook (infra/ansible/deploy.yml), which creates a placeholder until Certbot issues the real one.'
    fi
}

detect_data_service_changes() {
    heading 'Checking MySQL and Redis'
    local db_hash_planned redis_hash_planned
    # Resolved before anything is touched, so a failure stops the deploy while nothing has changed.
    db_hash_planned=$(planned_hash db) || die 'Compose could not compute the configuration hash of db; nothing was changed.'
    redis_hash_planned=$(planned_hash redis) || die 'Compose could not compute the configuration hash of redis; nothing was changed.'
    # Start only what is stopped: a running service whose definition changed is handled below, with its backup.
    if [ -z "$(dc ps -q --status running db)" ] || [ -z "$(dc ps -q --status running redis)" ]; then
        dc up -d --wait --no-recreate db redis
    fi
    # Both were just started: an empty hash is a failure to read it, never "unchanged".
    db_hash_before=$(running_hash db) && [ -n "$db_hash_before" ] || die 'Could not read the configuration label of the db container.'
    redis_hash_before=$(running_hash redis) && [ -n "$redis_hash_before" ] || die 'Could not read the configuration label of the redis container.'
    db_revision_before=$(revision_of db) || die 'Could not read the configuration revision of the db container.'
    redis_revision_before=$(revision_of redis) || die 'Could not read the configuration revision of the redis container.'
    if data_service_changed db "$db_hash_before" "$db_hash_planned"; then db_changed=true; fi
    if data_service_changed redis "$redis_hash_before" "$redis_hash_planned"; then redis_changed=true; fi
}

# MySQL root exists only as root@localhost: the check runs inside the database container, on its own socket, with the option file Compose mounts there
# (the password never appears in a command line). A container that predates the password files has none: the check is skipped, as database-accounts.sh does.
check_database_root_password() {
    heading 'Checking the MySQL root password'
    local db
    db=$(dc ps -q db)
    if [ -n "$db" ] && ! docker exec "$db" test -r /run/secrets/mysql_root_cnf; then
        echo 'The running database container predates the password files: the root password is checked after it is recreated.'
        return 0
    fi
    docker exec "$db" mysql --defaults-extra-file=/run/secrets/mysql_root_cnf --batch --execute='SELECT 1' >/dev/null ||
        die 'The MySQL root password in .deploy/secrets does not open the running database. MySQL keeps the password it was created with: put the previous db-root-password back in Parameter Store and run Configure, or change it in MySQL first.'
}

# Skipped quietly while the running db container predates the password files (deploy of the first release with them): the pre-migration backup
# then uses that container's own root password (backup.sh), the data services are recreated with the files, and the second call creates the account.
ensure_backup_account() {
    heading 'Checking the database backup account'
    # The script finds secrets next to itself by default, which is the release folder; they are in the state every release shares.
    BMH_DB_CONTAINER=$(dc ps -q db) bash "$RELEASE/scripts/database-accounts.sh" prepare
}

# Only after the release serves: everything that runs was recreated from the current configuration, and so is everything a rollback would start.
# A failure fails the run without undoing the release; running the deploy again finishes it.
retire_old_passwords() {
    heading 'Discarding old database passwords'
    BMH_DB_CONTAINER=$(dc ps -q db) bash "$RELEASE/scripts/database-accounts.sh" finish
}

# Password and ACL files of revisions that neither the current configuration nor any container of the project uses. The unnamed files of earlier
# releases are never touched: they are what a rollback to such a release reads.
remove_unused_secret_files() {
    local used containers file
    containers=$(docker ps -a -q --filter "label=com.docker.compose.project=$(bmh_project)") || return 0
    used=$(sed -n -E 's/^(DB|REDIS)_CONFIG_REVISION=//p' "$ROOT/.env" | tr -d "'\"")
    # shellcheck disable=SC2086
    [ -z "$containers" ] || used+=$'\n'$(docker inspect -f '{{range .Mounts}}{{println .Source}}{{end}}' $containers) || return 0
    for file in "$STATE"/secrets/*.r????????????????; do
        [ -f "$file" ] || continue
        grep -qF -- "${file##*.}" <<< "$used" || rm -f -- "$file"
    done
}

release_is_running_and_healthy() {
    [ -n "$old_web" ] || return 1
    [ "$maintenance" = false ] || return 1
    [ "$db_changed" = false ] || return 1
    [ "$redis_changed" = false ] || return 1
    [ "$(running_image web)" = "$image" ] || return 1
    [ "$(running_image scheduler)" = "$image" ] || return 1
    # Same image, but the settings Configure rendered from Parameter Store into .env may have changed: Compose's hash covers them.
    local service running planned
    for service in web scheduler; do
        running=$(running_hash "$service") && [ -n "$running" ] || die "Could not read the configuration label of the $service container; nothing was changed."
        planned=$(BMH_APP_IMAGE=$image planned_hash "$service") || die "Compose could not compute the configuration hash of $service; nothing was changed."
        if [ "$running" != "$planned" ]; then
            echo "$service: the configuration changed (same image)."
            return 1
        fi
    done
    [ "$(health "$old_web")" = healthy ] || return 1
    [ "$(health "$(dc ps -q scheduler)")" = healthy ]
}

# Decide from the database, always failing closed, before anything is touched.
check_schema() {
    heading 'Checking the database schema'
    local code=0
    BMH_APP_IMAGE=$image dc run --rm --no-deps -T web python -m app.database --check || code=$?
    pending=false
    case $code in
        0) echo 'The database already matches this release.' ;;
        10) pending=true ;;
        11) [ "$maintenance" = true ] || die 'Refused: a risky migration. Make it safe (expand/contract and state why in BMH_SAFE_REASON) or deploy with --maintenance.'
            echo 'WARNING: a risky migration runs under --maintenance; the site is down until it finishes.' >&2
            pending=true ;;
        # 13: the database is newer than this image (an older image is deployed). Any other 1 is an error.
        13) code=0
            BMH_APP_IMAGE=$image dc run --rm --no-deps -T web python -m app.database --check --rollback || code=$?
            case $code in
                0) echo 'Older image on a newer database: it works with the current tables; no migration.' ;;
                12) die 'Refused: this image needs tables or columns the database lacks.' ;;
                *) die "Refused: the database could not be checked (exit $code)." ;;
            esac ;;
        1) die 'Refused: the database could not be checked (see the message above).' ;;
        *) die "Refused: unexpected schema check result (exit $code)." ;;
    esac
}

# ---- Release steps ----
back_up_database_if_needed() {
    if [ "$pending" != true ] && [ "$db_changed" != true ] && [ "$maintenance" != true ]; then
        return 0
    fi
    heading 'Backing up the database'
    # backup.sh skips quietly while the database has no tables; any other failure stops the deploy here.
    local database
    database=$(dc ps -q db)
    # The host settings Configure wrote reach backup.sh only, as they do under the systemd unit.
    [ -f "$ROOT/.deploy/environment" ] || die 'Missing .deploy/environment: the server is not configured. Run the Configure step first.'
    (
        set -a
        # shellcheck source=/dev/null
        . "$ROOT/.deploy/environment"
        set +a
        BMH_DB_CONTAINER=$database bash "$RELEASE/scripts/backup.sh" pre-migration
    )
}

# What the previous MySQL needs is still there: its image, its volume, and the password files of its own configuration revision. The definition itself
# is proven by its hash. Files of a revision are never rewritten; the unnamed ones of earlier releases are not written by Configure any more.
previous_db_available() {
    local type where
    docker image inspect "$previous_db" >/dev/null 2>&1 || return 1
    while read -r type where; do
        case "$type" in
            '') ;;
            volume) docker volume inspect "$where" >/dev/null 2>&1 || return 1 ;;
            *)
                [ -e "$where" ] || return 1
                case "$where" in
                    */.deploy/secrets/*.r????????????????) [[ "$where" == *".$db_revision_before" ]] || return 1 ;;
                    */.deploy/secrets/*) [ -z "$db_revision_before" ] || return 1 ;;
                esac ;;
        esac
    done <<< "$db_mounts"
}

restore_restart_policy() {
    local id=$restart_off_id
    [ -n "$id" ] || return 0
    restart_off_id=''
    docker update --restart="$restart_off_policy" "$id" >/dev/null ||
        echo "WARNING: the restart policy of the MySQL container could not be put back. If the container still exists, run: docker update --restart=$restart_off_policy $id" >&2
}

# Docker starts a mysqld that exits again, so a failing one is never seen as stopped. With the restart off, a process that runs (it may be recovering)
# is left alone, and the container ends exited or becomes healthy. Returns with the policy back unless the container exited. A SIGKILL of this script
# or a crash of the host leaves the restart off: docs/OPERATIONS.md.
settle_failed_db() {
    local id=$1 waited now policy
    local untouched='Nothing was replaced. Inspect: scripts/compose.sh ps -a; scripts/compose.sh logs db. The application stays stopped.'
    policy=$(docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' "$id") && [ -n "$policy" ] ||
        die "Could not read the restart policy of the MySQL container. $untouched"
    restart_off_id=$id restart_off_policy=$policy
    docker update --restart=no "$id" >/dev/null || die "Could not turn off the restart of the MySQL container. $untouched"
    for ((waited = 0; ; waited += 2)); do
        now=$(docker inspect -f '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}' "$id") ||
            die "Could not read the state of the MySQL container. $untouched"
        case "$now" in
            'exited '*) return 0 ;;
            'running healthy') die "MySQL became healthy after all; run CD again. $untouched" ;;
        esac
        [ "$waited" -lt "${BMH_READY_TIMEOUT:-180}" ] || break
        sleep 2
    done
    restore_restart_policy
}

# MySQL or Redis changed (image or Compose definition): the only case with a short outage. A MySQL in-place
# data upgrade to a new series cannot be undone by starting the old version; that is the manual runbook.
update_data_services() {
    local previous_db previous_redis state restore_db=true restore_redis=true failed='' service series restored='' dbid partial planned now_id
    heading 'Updating MySQL and Redis'
    previous_db=$(running_image db)
    previous_redis=$(running_image redis)
    # The previous definition is the active release's, with the previous image and configuration revision. It is used only when it reproduces the
    # running container's hash, which proves it starts exactly what ran.
    [ "$(DB_VERSION=${previous_db#mysql:} previous_hash db)" = "$db_hash_before" ] || restore_db=false
    [ "$(REDIS_VERSION=${previous_redis#redis:} previous_hash redis)" = "$redis_hash_before" ] || restore_redis=false
    # A newer mysqld may already have upgraded the data dictionary: only a patch release is restored by itself.
    series=$(mysql_series "$previous_db")
    [ -n "$series" ] && [ "$series" = "$(mysql_series "$(planned_image db)")" ] || restore_db=false
    db_mounts=$(docker inspect -f '{{range .Mounts}}{{.Type}} {{or .Name .Source}}{{println}}{{end}}' "$(dc ps -a -q db)") ||
        die 'Could not read what the MySQL container mounts; MySQL and Redis were not replaced. The application stays stopped.'
    dc up -d --wait --wait-timeout 600 --no-deps db redis && {
        # A server Compose that hashes differently from its labels would restart them on every deploy.
        for service in db redis; do
            [ "$(running_hash "$service")" = "$(planned_hash "$service")" ] ||
                echo "WARNING: $service still differs from its definition after the restart; the next deploy will restart it again. Check the Compose version." >&2
        done
        return 0
    }
    # Compose stops waiting at the first unhealthy service: the other one may still be starting, which is not a failure.
    for service in db redis; do
        now_id=$(dc ps -a -q "$service") || now_id=''
        { wait_healthy "$now_id" && alive "$now_id"; } || failed+=" $service"
    done
    phase=data_services
    # `up` reported an error but both look healthy now: nothing is known to be broken, so nothing is replaced.
    [ -n "$failed" ] ||
        die 'Compose reported an error while starting MySQL or Redis, although both look healthy now. Nothing was replaced. Inspect: scripts/compose.sh ps; scripts/compose.sh logs db redis. The application stays stopped.'
    case "$failed" in
        *' db'*)
            dbid=$(dc ps -a -q db)
            [ -n "$dbid" ] || die 'The MySQL container is missing after the restart. Inspect: scripts/compose.sh ps -a; scripts/compose.sh logs db. The application stays stopped.'
            if [ "$restore_db" = true ] && ! previous_db_available; then restore_db=false; fi
            state=$(docker inspect -f '{{.State.Status}}' "$dbid" 2>/dev/null || echo unknown)
            planned=$(planned_image db)
            # The same MySQL version (another build or other settings) has no data upgrade to undo.
            if [ "$state" != exited ] && [ "$db_changed" = true ] && [ "$restore_db" = true ] && [ "${previous_db%@*}" = "${planned%@*}" ]; then
                settle_failed_db "$dbid"
                state=$(docker inspect -f '{{.State.Status}}' "$dbid" 2>/dev/null || echo unknown)
            fi
            # Still starting or recovering: replacing it now could corrupt the data.
            [ "$state" = exited ] ||
                die "The new MySQL did not become healthy but is not stopped (state: $state; it may be recovering). Inspect the MySQL logs: scripts/compose.sh logs db. The application stays stopped." ;;
    esac
    case "$failed" in *' db'*) [ "$restore_db" = true ] ||
        die 'MySQL did not become healthy with the new image or configuration, and the previous one cannot be started by itself: a different MySQL series may have upgraded the data, the active release does not reproduce the container that ran, or its image, volume or password files are not there. Do not start the old MySQL by hand; the pre-update backup is in S3 (mysql/pre-migration/). The settings come from docker-compose.prod.yml, versions.env and Parameter Store (rendered into .env by Configure): never edit .env by hand. The application stays stopped.' ;; esac
    case "$failed" in *' redis'*) [ "$restore_redis" = true ] ||
        die 'Redis did not become healthy with the new configuration, and the active release does not reproduce the container that ran. The settings come from docker-compose.prod.yml, versions.env and Parameter Store (rendered into .env by Configure): never edit .env by hand. The application stays stopped.' ;; esac
    for service in $failed; do
        case "$service" in db) restored+="${restored:+, }$previous_db" ;; *) restored+="${restored:+, }$previous_redis" ;; esac
    done
    echo "MySQL or Redis did not become healthy: restarting the previous image and configuration ($restored)." >&2
    # shellcheck disable=SC2086
    DB_VERSION=${previous_db#mysql:} REDIS_VERSION=${previous_redis#redis:} previous_dc up -d --wait --wait-timeout 600 --no-deps ${failed# } ||
        die 'The previous images did not start either: inspect the data volumes before anything else.'
    # A replaced container took its policy with it; one that was only started again gets it back.
    if [ -n "$restart_off_id" ]; then
        now_id=$(dc ps -a -q db) || now_id=$restart_off_id
        [ "$now_id" = "$restart_off_id" ] || restart_off_id=''
        restore_restart_policy
    fi
    # The previous MySQL/Redis run again; the application is still stopped.
    phase=app_stopped
    # One service was updated and is healthy while the other failed and went back: the old application was written for the data services as they were, not for
    # this mixture, so it stays stopped and the site stays on the maintenance page until someone decides.
    partial=''
    if [ "$db_changed" = true ]; then case "$failed" in *' db'*) ;; *) partial+=' MySQL' ;; esac; fi
    if [ "$redis_changed" = true ]; then case "$failed" in *' redis'*) ;; *) partial+=' Redis' ;; esac; fi
    if [ -n "$partial" ]; then
        echo "${partial# } was updated and is healthy, while the other data service failed and was put back. The old application is NOT restarted against this mixture; it stays stopped behind the maintenance page. Decide with: scripts/compose.sh ps; scripts/compose.sh logs db redis." >&2
    elif [ -n "$old_web$old_scheduler" ]; then
        # shellcheck disable=SC2086
        docker start $old_web $old_scheduler $old_pma >/dev/null 2>&1 || true
        # The routing file says maintenance since the site was closed: it must name the old web container again before Nginx reloads, or the reload would keep
        # the site closed (and the file would disagree with what runs).
        [ -z "$old_web" ] || { wait_healthy "$old_web" && select_upstream "$old_web" && reload_nginx && drain_nginx; } ||
            echo 'WARNING: the old web container is not serving; inspect it.' >&2
    fi
    phase=restored
    return 1
}

migrate_database() {
    local risky=() project oneoff phase_before=$phase
    heading 'Migrating the database'
    # A killed deploy can leave its migration container running: never start a second one.
    project=${COMPOSE_PROJECT_NAME:-$(basename "$ROOT")}
    oneoff=$(docker ps -q --filter label=com.docker.compose.oneoff=True --filter "label=com.docker.compose.project=${project,,}") ||
        die 'Could not list the one-off containers of this project, so a running migration cannot be ruled out. Nothing was migrated.'
    if [ -n "$oneoff" ]; then
        die 'A one-off container of this project is still running (an earlier migration?). Inspect it with docker ps, then retry.'
    fi
    if [ "$maintenance" = true ]; then
        risky=(--allow-risky)
    fi
    phase=migrating
    touch "$STATE/migrations.log"
    chmod 600 "$STATE/migrations.log"
    BMH_APP_IMAGE=$image dc run --rm --no-deps -T web python -m app.database "${risky[@]}" 2>&1 | tee "$STATE/migrations.log"
    phase=$phase_before
}

# Ready for traffic: healthy, serving this release, its static files cached.
prepare_candidate() {
    wait_healthy "$candidate"
    check_release "$candidate"
    cache_release_assets "$candidate"
}

# Checked inside the container, before nginx sends it any traffic.
check_release() {
    local container=$1 headers
    headers=$(docker exec "$container" curl -fsS -D - -o /dev/null http://127.0.0.1:5000/health) || return 1
    if ! grep -iqxF "x-bmh-release: $release" < <(tr -d '\r' <<< "$headers"); then
        echo "Container $container does not report release $release." >&2
        return 1
    fi
    docker exec "$container" curl -fsS -o /dev/null http://127.0.0.1:5000/login
}

# Nginx serves a release's static files from its cache folder, so the folder must hold exactly this image's files.
# Extract them every time; a folder cached earlier is kept only when identical. Fails before any traffic moves.
cache_release_assets() {
    local target=$STATE/assets/$release fresh
    fresh=$(mktemp -d "$STATE/assets/.extract.XXXXXX")
    if ! { docker cp "$1:/app/app/static/." "$fresh/" && chmod -R a+rX "$fresh"; }; then
        rm -rf -- "$fresh"
        return 1
    fi
    if [ ! -d "$target" ]; then
        mv "$fresh" "$target" || { rm -rf -- "$fresh"; return 1; }
    elif ! diff -rq "$fresh" "$target" >/dev/null; then
        rm -rf -- "$fresh"
        echo "The cached assets in .deploy/assets/$release differ from image $image. Nothing was switched. Move that folder aside and deploy again." >&2
        return 1
    else
        rm -rf -- "$fresh"
    fi
    # The two newest folders are kept.
    touch "$target"
}

# ---- After the release ----
# Proxy and phpMyAdmin: Compose recreates only what changed. This also starts phpMyAdmin after a maintenance window stopped it.
update_other_services() {
    heading 'Updating the other services'
    dc up -d --no-deps nginx phpmyadmin
    wait_healthy "$(dc ps -q nginx)"
}

# Whether visitors get the release just started: HTTPS through Nginx on this host answers /login with this release's ID.
public_release_served() {
    bmh_public_curl --fail -D "$STATE/smoke.headers" -o /dev/null "https://$DOMAIN/login" 2>/dev/null &&
        grep -iqxF "x-bmh-release: $release" < <(tr -d '\r' < "$STATE/smoke.headers")
}

wait_public_release() {
    local served=false
    for _ in $(seq 1 "${BMH_SMOKE_ATTEMPTS:-15}"); do
        if public_release_served; then
            served=true
            break
        fi
        sleep 2
    done
    rm -f "$STATE/smoke.headers"
    [ "$served" = true ]
}

check_public_https() {
    heading 'Checking public HTTPS'
    local proxy_image
    proxy_image=$(running_image nginx)
    if [ "$proxy_image" != "$BMH_NGINX_IMAGE" ]; then
        die "Nginx runs $proxy_image, not $BMH_NGINX_IMAGE. Inspect: scripts/compose.sh ps nginx; then deploy again."
    fi
    if ! wait_public_release; then
        die "Public HTTPS check failed: https://$DOMAIN/login did not serve release $release. The new release is running; inspect nginx and web logs, or deploy an older image."
    fi
}

remove_old_images_and_assets() {
    heading 'Removing old images and assets'
    remove_old_images
    { ls -1dt "$STATE"/assets/*/ 2>/dev/null || true; } | tail -n +3 | while IFS= read -r directory; do rm -rf -- "$directory"; done
    # Extractions an interrupted deploy left behind (the glob above skips dot folders).
    rm -rf -- "$STATE"/assets/.extract.*
}

remove_old_images() {
    local keep id previous nginx_repository=${BMH_NGINX_IMAGE%@*}
    # The repository alone: without the digest (above) or the tag (after the last slash, as a registry can have a port).
    [[ "${nginx_repository##*/}" != *:* ]] || nginx_repository=${nginx_repository%:*}
    # Keep the images just replaced and those of the previous release (for a quick rollback), and delete older application and Nginx images. The images just
    # replaced are this release's own when only the settings changed; activate_release's record then still names the release before. Without a valid record
    # an installed release removes no image.
    previous=$(cat "$STATE/previous-release" 2>/dev/null || true)
    if [[ ! "$previous" =~ ^[0-9a-f]{40}$ ]]; then
        previous=
        if [ "$RELEASE" != "$ROOT" ]; then
            echo 'No previous release is recorded: the images are kept.'
            return 0
        fi
    fi
    # Nginx images carry no label of ours, so they are found by their repository; Docker refuses to remove an image a container uses.
    keep=$(for ref in "$image" "$old_image" "$BMH_NGINX_IMAGE" "$old_nginx_image"; do
        [ -z "$ref" ] || docker image inspect -f '{{.Id}}' "$ref" 2>/dev/null || true
    done
    [ -z "$previous" ] || docker image ls -q --no-trunc --filter "label=org.opencontainers.image.revision=$previous") || {
        echo 'The images of the previous release could not be listed: the images are kept.'
        return 0
    }
    for id in $({ docker image ls -q --no-trunc --filter label=io.bmh.app=true
                  docker image ls -q --no-trunc --filter "reference=$nginx_repository"; } | sort -u); do
        grep -qxF "$id" <<< "$keep" || docker image rm "$id" >/dev/null 2>&1 || true
    done
}

# The release becomes the active one only now, after it answered over HTTPS: `current` (what the systemd units and an operator use) is switched
# atomically (rename over the link), and the release it replaces is remembered as the one to roll back to. Nothing to do in a plain checkout.
activate_release() {
    [ "$RELEASE" != "$ROOT" ] || return 0
    local name previous
    name=$(basename "$RELEASE")
    previous=$(readlink "$ROOT/current" 2>/dev/null || true)
    [ "$previous" != "releases/$name" ] || return 0
    if [ -n "$previous" ]; then
        printf '%s\n' "${previous#releases/}" > "$STATE/previous-release.new"
        mv "$STATE/previous-release.new" "$STATE/previous-release"
    fi
    ln -sfn "releases/$name" "$ROOT/current.new"
    mv -T "$ROOT/current.new" "$ROOT/current"
    echo "Release $name is now the active release (current)."
}

# Release folders are kept for a rollback: the active one, the one before it, this one and the newest few; older ones and the leftovers of an
# interrupted preparation go. Runs inside the deploy's critical section, so no other release is being activated meanwhile.
prune_releases() {
    [ "$RELEASE" != "$ROOT" ] || return 0
    local protected directory
    protected="|$(readlink "$ROOT/current" 2>/dev/null | sed 's#^releases/##')|$(cat "$STATE/previous-release" 2>/dev/null || true)|$(basename "$RELEASE")|"
    { ls -1dt "$ROOT"/releases/*/ 2>/dev/null || true; } | tail -n +5 | while IFS= read -r directory; do
        case "$protected" in *"|$(basename "$directory")|"*) continue ;; esac
        chmod -R u+w "$directory"
        rm -rf -- "$directory"
    done
    find "$ROOT/releases" -maxdepth 1 -name '.prepare-*' -mmin +1440 -exec chmod -R u+w {} + -exec rm -rf -- {} + 2>/dev/null || true
}

# ---- Failure recovery ----
on_exit() {
    local status=$?
    trap - EXIT INT TERM
    if [ "$status" -ne 0 ]; then
        restore_restart_policy
        recover_from_failure
        # The release that took traffic is the one running: `current` says so until CD (or an operator) deploys another. Otherwise it stays on the old release.
        if [ -e "$STATE/$MARKER" ]; then activate_release || echo 'WARNING: could not switch current to the release that is running.' >&2; fi
        echo 'Deployment FAILED.' >&2
    fi
    exit "$status"
}

mark_traffic_moved() { : > "$STATE/$MARKER"; }

# An operator ran --maintenance by hand: nobody, not CD, will roll it back, so a failure after the switch must not leave a half-finished release serving.
manual_maintenance() { [ "$path" = maintenance ] && [ "$maintenance" = true ]; }

# After a failure while closing the site: the routing as it was before keeps the old release serving.
restore_previous_route() {
    if bmh_restore_route "$previous_route"; then
        echo 'The previous routing was put back and loaded; nothing was stopped.' >&2
    else
        echo 'WARNING: the previous routing could not be put back and loaded, so .deploy/routing/web.conf and what Nginx runs may disagree. Inspect: cat .deploy/routing/web.conf; scripts/compose.sh exec nginx nginx -t' >&2
    fi
}

# The application must not serve and the persisted routing must say so: remove what was started, write the maintenance route, load it, and prove it with a request.
# A successful reload alone is not proof, so when the page cannot be shown the failure is reported as unverified protection.
close_site_again() {
    remove_new_web_containers
    dc stop scheduler >/dev/null 2>&1 || true
    # Nothing of the new release may keep answering, whatever Nginx has loaded.
    if [ -n "$(dc ps -q --status running web)" ]; then
        echo 'WARNING: a web container is still running after the attempt to remove the new one. Stop it by hand: scripts/compose.sh stop web' >&2
    fi
    # The new release no longer holds traffic: the marker must not make CD or on_exit treat it as live.
    rm -f "$STATE/$MARKER"
    if bmh_apply_maintenance_route; then
        echo 'The site is on the maintenance page again (a request confirmed it) and the restore window, if any, is still open.' >&2
    else
        echo 'WARNING: MAINTENANCE PROTECTION COULD NOT BE VERIFIED. The new web container was stopped and .deploy/routing/web.conf is the maintenance route, but Nginx did not reload or did not answer with the maintenance page. Inspect: scripts/compose.sh exec nginx nginx -t; curl -sI https://<domain>/login' >&2
    fi
    echo "$app_stopped_message" >&2
}

# What a failed or interrupted deploy leaves behind depends only on the path it took and the phase it reached.
recover_from_failure() {
    local scheduler_stopped=false
    app_stopped_message="The application is stopped. Fix the cause, or restore the old release: scripts/deploy.sh ${old_image:-<no previous release>}"
    # The rolling path stops the old scheduler only to migrate, and only when there is one.
    if [ "$path" = rolling ] && [ "$pending" = true ] && [ -n "$old_scheduler" ]; then
        scheduler_stopped=true
    fi

    case $phase in
        preparing | restored) ;;
        closing)
            restore_previous_route
            ;;
        app_stopped)
            echo "$app_stopped_message" >&2
            ;;
        data_services)
            echo 'The application is stopped because MySQL or Redis did not start. Do not redeploy the old image. Inspect: scripts/compose.sh ps; scripts/compose.sh logs db redis. Then put docker-compose.prod.yml and versions.env back to the previous commit (or restore the previous Parameter Store value and run Configure) and run scripts/deploy.sh <image> again. If MySQL is the one that did not start, read "MySQL did not start" in docs/OPERATIONS.md before removing its container.' >&2
            ;;
        migrating)
            if [ "$path" = maintenance ]; then
                echo 'Migration failed. The web container is stopped. Nothing was restarted over it.' >&2
                echo 'The scheduler is still stopped.' >&2
            else
                echo 'Migration failed. The old web container keeps serving. Nothing was restarted over it.' >&2
                if [ "$scheduler_stopped" = true ]; then
                    echo 'The scheduler is still stopped.' >&2
                fi
            fi
            echo "Inspect: .deploy/migrations.log, then: BMH_APP_IMAGE=$image scripts/compose.sh run --rm --no-deps -T web flask --app app.database:create_migration_app db current" >&2
            ;;
        starting | routed)
            if [ "$path" = maintenance ]; then
                close_site_again
            else
                if [ "$phase" = routed ]; then
                    { select_upstream "$old_web" && reload_nginx && drain_nginx; } ||
                        echo 'WARNING: could not route back to the old web container; inspect nginx.' >&2
                fi
                remove_new_web_containers
                if [ "$scheduler_stopped" = true ]; then
                    restart_old_scheduler
                fi
            fi
            ;;
        scheduler_stopped | live | released)
            if manual_maintenance; then
                close_site_again
            elif [ "$phase" != released ] && [ "$scheduler_stopped" = true ]; then
                restart_old_scheduler
            fi
            ;;
    esac
}

# Compose may have created a container before failing or being interrupted: remove only new ones.
remove_new_web_containers() {
    local extra
    for extra in $(dc ps -a -q web); do
        grep -qxF "$extra" <<< "$web_before" && continue
        touch "$STATE/last-failed-deploy.log"; chmod 600 "$STATE/last-failed-deploy.log"
        docker logs --tail 200 "$extra" >> "$STATE/last-failed-deploy.log" 2>&1 || true
        docker stop --time 30 "$extra" >/dev/null 2>&1 || true
        docker rm "$extra" >/dev/null 2>&1 || true
    done
}

restart_old_scheduler() {
    docker start "$old_scheduler" >/dev/null 2>&1 || echo 'WARNING: could not restart the scheduler; start it manually.' >&2
}

# ---- Recipe ----
# No web running, --maintenance, or MySQL/Redis changed: the only cases with a short outage.
needs_maintenance_page() {
    [ -z "$old_web" ] || [ "$maintenance" = true ] || [ "$db_changed" = true ] || [ "$redis_changed" = true ]
}

# CD sets BMH_ALLOW_DOWNTIME=0 unless a person ticked "Allow planned downtime"; unset means a person runs this script by hand, which allows it.
# A deploy that would stop the application for a MySQL or Redis change is then deferred before anything is stopped: the requirement is printed on one
# line for CD to report (tasks/release.yml) and the script exits with DEFERRED. Never deferred: bringing back an application that is not running (an
# outage or a first deploy: nothing serves that could be kept), --maintenance (a person), and the automatic rollback (roll_back.sh allows it).
DEFERRED=75
defer_planned_downtime_unless_allowed() {
    [ "${BMH_ALLOW_DOWNTIME:-1}" = 0 ] || return 0
    [ "$maintenance" = false ] || return 0
    [ "$db_changed" = true ] || [ "$redis_changed" = true ] || return 0
    local reason='' services='web, scheduler, phpMyAdmin' downtime='' backup='' page
    if [ "$db_changed" = true ]; then
        reason='the MySQL container changes (image or settings)'
        services="$services, MySQL"
        downtime='about 2-5 minutes'
        backup='taken automatically before MySQL changes'
    fi
    if [ "$redis_changed" = true ]; then
        reason="${reason:+$reason; }the Redis container changes (image or settings)"
        services="$services, Redis"
        downtime=${downtime:-about 1-2 minutes}
        backup=${backup:-not needed: MySQL does not change}
    fi
    if alive "$(dc ps -q nginx)"; then page='yes: visitors see the maintenance page'; else page='no: Nginx is not serving'; fi
    printf 'BMH-MAINTENANCE: {"release": "%s", "reason": "%s", "services": "%s", "downtime": "%s", "maintenance_page": "%s", "backup": "%s"}\n' \
        "$release" "$reason" "$services" "$downtime" "$page" "$backup"
    echo "Deferred: this release needs planned downtime ($reason). Nothing was stopped. Run CD by hand with \"Allow planned downtime\" ticked."
    trap - EXIT INT TERM
    exit "$DEFERRED"
}

# Visitors see Nginx's maintenance page while the application is stopped, and never reach the new web container before a request has shown that Nginx serves it.
deploy_with_maintenance_page() {
    local nginx_running
    path=maintenance
    heading 'Closing the site (visitors see the maintenance page)'
    # What a failure here must put back: nothing has been stopped yet, so the routing as it was keeps the old release serving.
    previous_route=$(cat "$STATE/routing/web.conf" 2>/dev/null || true)
    phase=closing
    bmh_apply_maintenance_route ||
        die 'Nginx could not be switched to the maintenance page, or it did not answer with it. Nothing was stopped.'
    heading 'Stopping the application'
    phase=app_stopped
    # phpMyAdmin can write to the database, so it stops with the application and starts again only in update_other_services, after a release serves.
    old_pma=$(dc ps -q --status running phpmyadmin)
    dc stop web scheduler phpmyadmin
    if [ "$db_changed" = true ] || [ "$redis_changed" = true ]; then
        update_data_services
    fi
    if [ "$pending" = true ]; then
        migrate_database
    fi
    heading 'Starting the new web container'
    phase=starting
    BMH_APP_IMAGE=$image dc up -d --no-deps --force-recreate web
    candidate=$(dc ps -q web)
    prepare_candidate
    heading 'Switching traffic to the new web container'
    # From the moment the routing file names the candidate until a request shows the release being served, the state is unproven: recovery closes the site again.
    phase=routed
    select_upstream "$candidate"
    # Not knowing whether Nginx runs must not skip the proof: the deploy fails here and recovery closes the site again.
    # A stopped Nginx is started by update_other_services and the release is proven by check_public_https before the deploy succeeds.
    nginx_running=$(dc ps -q --status running nginx) || die 'Could not tell whether Nginx is running, so the new release was not proven to be served.'
    if [ -n "$nginx_running" ]; then
        if ! { reload_nginx && drain_nginx && wait_public_release; }; then
            die 'Nginx did not serve the new release over HTTPS after the switch (a reload that succeeds only says the configuration was accepted).'
        fi
    fi
    phase=live
    mark_traffic_moved
}

# The old web container keeps serving until Nginx has drained it.
deploy_rolling() {
    path=rolling
    # The switch below runs inside Nginx. When it is not serving (the release before broke it), this release's Nginx starts first, on the route it already has.
    if ! alive "$(dc ps -q nginx)"; then
        heading 'Starting Nginx, which is not serving'
        dc up -d --no-deps nginx
        wait_healthy "$(dc ps -q nginx)"
    fi
    if [ "$pending" = true ]; then
        if [ -n "$old_scheduler" ]; then
            heading 'Stopping the scheduler for the migration'
            phase=scheduler_stopped
            dc stop scheduler
        fi
        migrate_database
    fi
    heading 'Starting the new web container beside the old one'
    phase=starting
    BMH_APP_IMAGE=$image dc up -d --no-deps --no-recreate --scale web=2 web
    candidate=$(dc ps -q web | grep -vxF "$old_web" || true)
    if [ "$(printf '%s\n' "$candidate" | grep -c .)" -ne 1 ]; then
        die 'Could not identify the new web container.'
    fi
    prepare_candidate
    heading 'Switching traffic to the new web container'
    phase=routed
    introduce_upstream "$candidate"
    select_upstream "$candidate"
    reload_nginx
    drain_nginx
    # From here the new container is the live one: a cancel must not route back to the old one.
    phase=live
    mark_traffic_moved
    echo 'Old proxy requests drained; stopping the previous web container.'
    docker stop --time 150 "$old_web" >/dev/null
    docker rm "$old_web" >/dev/null
}

main() {
    parse_arguments "$@"
    prepare_environment
    rm -f "$STATE/$MARKER"
    # Installed here: a failure before this point has changed nothing and prints no recovery text.
    trap on_exit EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM

    prepare_images
    check_server_is_ready
    detect_data_service_changes
    defer_planned_downtime_unless_allowed
    check_database_root_password
    ensure_backup_account

    if release_is_running_and_healthy; then
        echo 'This release is already running and healthy; checking the other services.'
    else
        check_schema
        back_up_database_if_needed
        # Kept for recovery, the rollback hint and the image clean-up.
        old_scheduler=$(dc ps -q scheduler)
        old_image=$(running_image web)
        old_nginx_image=$(running_image nginx)
        web_before=$(dc ps -a -q web)
        if needs_maintenance_page; then
            deploy_with_maintenance_page
        else
            deploy_rolling
        fi
        heading 'Starting the new scheduler'
        BMH_APP_IMAGE=$image dc up -d --no-deps scheduler
        # Compose replaced the old scheduler.
        phase=released
        wait_healthy "$(dc ps -q scheduler)"
    fi

    # The data services may have been recreated above, with the password files.
    ensure_backup_account
    update_other_services
    check_public_https
    activate_release
    if [ -n "$path" ]; then
        remove_old_images_and_assets
    fi
    prune_releases
    rm -f "$STATE/$MARKER"
    # A deploy that follows a restore ends the restore: the application runs again.
    rm -f "$STATE/restore-in-progress"
    # The release is live and recorded: a failure from here on must not close the site or make CD roll it back.
    phase=finished
    retire_old_passwords
    remove_unused_secret_files
    echo "Deployed release $release ($image)."
}

main "$@"
