#!/usr/bin/env bash
# Deploy one application image. A rollback is the same command with an older image.
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: scripts/deploy.sh IMAGE [--maintenance]

  IMAGE          Registry image to deploy (@sha256 digest or tag). The proxy image comes from BMH_NGINX_IMAGE.
  --maintenance  Manual: stop the application, back up, migrate, start. Allows a risky migration.

Rollback: run this script with an older image.
EOF
}

image= maintenance=false
for argument in "$@"; do
    case "$argument" in
        --help|-h) usage; exit 0 ;;
        --maintenance) maintenance=true ;;
        -*) echo "Unknown option: $argument" >&2; usage >&2; exit 2 ;;
        *) [ -z "$image" ] || { usage >&2; exit 2; }; image=$argument ;;
    esac
done
[ -n "$image" ] || { usage >&2; exit 2; }

# A dropped SSH session must not kill a deploy half way.
trap '' HUP PIPE
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"
STATE=$ROOT/.deploy
die() { echo "$*" >&2; exit 1; }
[ -f .env ] || die 'Missing .env: the server is not configured. Run the Configure step first.'

# One deploy at a time. Backups use their own lock (.deploy/lock) until the backup rewrite.
# The kernel releases the lock when the script ends, even when it is killed.
mkdir -p "$STATE/routing" "$STATE/assets"
chmod 755 "$STATE/routing" "$STATE/assets"
exec 9> "$STATE/deploy.lock"
flock -n 9 || die 'Another deploy is running (.deploy/deploy.lock is held); wait for it to finish.'

# Compose reads .env itself; versions.env holds the image versions.
export COMPOSE_FILE=docker-compose.prod.yml
[ ! -f "$STATE/compose.logging.yml" ] || COMPOSE_FILE+=:.deploy/compose.logging.yml
dc() { docker compose --env-file versions.env --env-file .env "$@"; }
DOMAIN=$(sed -n "s/^DOMAIN=[\"']\{0,1\}\([A-Za-z0-9.-]*\)[\"']\{0,1\}$/\1/p" .env)
[ -n "$DOMAIN" ] || die 'DOMAIN is missing from .env.'

old_web= old_image= old_scheduler= candidate= web_before= migration_note=
candidate_routed=false swapped=false start_attempted=false outage=false scheduler_stopped=false migrating=false
draining_workers=
cleanup() {
    local status=$?
    trap - EXIT INT TERM
    if [ "$status" -ne 0 ]; then
        if [ "$start_attempted" = true ] && [ "$swapped" != true ]; then
            # Compose may have created a container before failing or being interrupted: remove only new ones.
            if [ "$candidate_routed" = true ] && [ -n "$old_web" ]; then
                { select_upstream "$old_web" && reload_nginx && drain_nginx; } ||
                    echo 'WARNING: could not route back to the old web container; inspect nginx.' >&2
            fi
            for extra in $(dc ps -a -q web); do
                printf '%s\n' "$web_before" | grep -qxF "$extra" && continue
                touch "$STATE/last-failed-deploy.log"; chmod 600 "$STATE/last-failed-deploy.log"
                docker logs --tail 200 "$extra" >> "$STATE/last-failed-deploy.log" 2>&1 || true
                docker stop --time 30 "$extra" >/dev/null 2>&1 || true
                docker rm "$extra" >/dev/null 2>&1 || true
            done
        fi
        if [ "$migrating" = true ]; then
            echo "Migration failed. $migration_note Nothing was restarted over it." >&2
            [ "$scheduler_stopped" != true ] && [ "$outage" != true ] || echo 'The scheduler is still stopped.' >&2
            echo "Inspect: migrations.log, then: COMPOSE_FILE=docker-compose.prod.yml BMH_APP_IMAGE=$image docker compose --env-file versions.env --env-file .env run --rm --no-deps -T web flask --app app.database:create_migration_app db current" >&2
        elif [ "$outage" = true ]; then
            echo "The application is stopped. Fix the cause, or restore the old release: scripts/deploy.sh ${old_image:-<no previous release>}" >&2
        elif [ "$scheduler_stopped" = true ] && [ -n "$old_scheduler" ]; then
            docker start "$old_scheduler" >/dev/null 2>&1 || echo 'WARNING: could not restart the scheduler; start it manually.' >&2
        fi
        echo 'Deployment FAILED.' >&2
    fi
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

wait_healthy() {
    local container=$1 status= waited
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

# Checked inside the container, before nginx sends it any traffic.
check_release() {
    local container=$1 headers
    headers=$(docker exec "$container" curl -fsS -D - -o /dev/null http://127.0.0.1:5000/health) || return 1
    if ! printf '%s\n' "$headers" | tr -d '\r' | grep -iqxF "x-bmh-release: $release"; then
        echo "Container $container does not report release $release." >&2
        return 1
    fi
    docker exec "$container" curl -fsS -o /dev/null http://127.0.0.1:5000/login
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

# Copy before routing traffic; an existing release stays as it is. Touch it: the two newest are kept.
cache_release_assets() {
    local target=$STATE/assets/$release staging
    if [ ! -d "$target" ]; then
        staging=$(mktemp -d "$STATE/assets/.extract.XXXXXX")
        if ! { docker cp "$1:/app/app/static/." "$staging/" && chmod -R a+rX "$staging" && mv "$staging" "$target"; }; then
            rm -rf -- "$staging"
            return 1
        fi
    fi
    touch "$target"
}

worker_pids() { dc exec -T nginx ps -o pid,args | awk '$2 == "nginx:" && $3 == "worker" && $4 == "process" {print $1}'; }

reload_nginx() {
    # Reload is asynchronous: capture the old generation of workers before signalling.
    draining_workers=$(worker_pids) || return 1
    dc exec -T nginx nginx -t && dc exec -T nginx nginx -s reload
}

select_upstream() {
    local name
    name=$(docker inspect -f '{{.Name}}' "$1") || return 1
    name=${name#/}
    [[ "$name" =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*$ ]] || return 1
    printf 'server %s:5000;\n' "$name" > "$STATE/routing/web.conf.new"
    chmod 644 "$STATE/routing/web.conf.new"
    mv "$STATE/routing/web.conf.new" "$STATE/routing/web.conf"
}

drain_nginx() {
    local count workers pid
    for ((count = 0; count < 330; count++)); do
        workers=$(worker_pids) || return 1
        for pid in $draining_workers; do
            if printf '%s\n' "$workers" | grep -qxF "$pid"; then sleep 1; continue 2; fi
        done
        return 0
    done
    echo 'Proxy requests are still draining; old app must remain running.' >&2
    return 1
}

# Image Compose will use for a service, and the one its running container uses.
planned_image() { printf '%s\n' "$compose_config" | awk -v s="$1:" '/^  [^ ]/ {on = ($1 == s)} on && $1 == "image:" {print $2}'; }
health() { docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$1" 2>/dev/null || true; }
running_image() { local c; c=$(dc ps -q "$1"); [ -z "$c" ] || docker inspect -f '{{.Config.Image}}' "$c"; }

# Compose labels every container with the hash of the whole service definition it was created from
# (image, command, environment, healthcheck, volumes, stop_grace_period...), and `config --hash` computes
# the same hash for the definition on disk: the two are equal exactly when `up` would keep the container.
# One caveat, deliberate: the environment is part of the definition, so a rotated database or Redis secret
# counts as a change. For Redis that is right (the password is a command flag, only a restart applies it).
# For MySQL the user's password only changes with ALTER USER; recreating the container then fails its health
# check until that was done, which stops the deploy with the app still stopped and the maintenance page up.
# A Compose upgrade that changes how it hashes causes one extra restart behind the maintenance page.
planned_hash() {
    local hash
    hash=$(dc config --hash="$1" | awk -v s="$1" '$1 == s {print $2}')
    [ -n "$hash" ] || die "Compose gave no configuration hash for $1."
    printf '%s\n' "$hash"
}
running_hash() { local c; c=$(dc ps -q "$1"); [ -z "$c" ] || docker inspect -f '{{index .Config.Labels "com.docker.compose.config-hash"}}' "$c"; }
# True when the running container no longer matches its definition; says why.
data_service_changed() {
    local now
    now=$(running_hash "$1")
    [ -n "$now" ] && [ "$now" != "$(planned_hash "$1")" ] || return 1
    if [ "$(running_image "$1")" != "$(planned_image "$1")" ]; then
        echo "$1: the image changed ($(running_image "$1") to $(planned_image "$1"))."
    else
        echo "$1: the configuration changed (same image)."
    fi
}

backup_database() {
    echo 'Backing up the database...'
    python3 scripts/backup_database.py --container "$(dc ps -q db)" --kind pre-migration --allow-empty-database
}

migrate_database() {
    local risky=()
    # A killed deploy can leave its migration container running: never start a second one.
    project=${COMPOSE_PROJECT_NAME:-$(basename "$ROOT")}
    [ -z "$(docker ps -q --filter label=com.docker.compose.oneoff=True --filter "label=com.docker.compose.project=${project,,}")" ] ||
        die 'A one-off container of this project is still running (an earlier migration?). Inspect it with docker ps, then retry.'
    [ "$maintenance" != true ] || risky=(--allow-risky)
    migrating=true
    migration_note='The old web container keeps serving.'
    [ "$outage" != true ] || migration_note='The web container is stopped.'
    touch migrations.log
    chmod 600 migrations.log
    BMH_APP_IMAGE=$image dc run --rm --no-deps -T web python scripts/init_database.py "${risky[@]}" 2>&1 | tee migrations.log
    migrating=false
}

# MySQL or Redis changed (image or Compose definition): the only case with a short outage. A MySQL in-place
# data upgrade (8.0 to 8.4) cannot be undone by starting the old version; that is the manual runbook.
update_data_services() {
    local previous_db previous_redis state restorable=true
    previous_db=$(running_image db)
    previous_redis=$(running_image redis)
    # The old definition is not kept on disk. Starting the previous images brings it back only when that
    # reproduces the running containers' hashes, which proves that nothing but the image changed.
    [ "$(DB_VERSION=${previous_db#mysql:} dc config --hash=db | awk '{print $2}')" = "$db_hash_before" ] &&
        [ "$(REDIS_VERSION=${previous_redis#redis:} dc config --hash=redis | awk '{print $2}')" = "$redis_hash_before" ] || restorable=false
    echo 'A database or Redis definition changed: restarting them behind the maintenance page.'
    dc up -d --wait --wait-timeout 600 --no-deps db redis && return 0
    state=$(docker inspect -f '{{.State.Status}}' "$(dc ps -a -q db)" 2>/dev/null || echo unknown)
    if [ "$db_changed" = true ] && [ "$state" != exited ]; then
        # Still starting or recovering: replacing it now could corrupt the data.
        die 'The new MySQL did not become healthy but is still running (it may be recovering). Inspect the MySQL logs: docker compose logs db. The application stays stopped.'
    fi
    if [ "$restorable" != true ]; then
        # The previous configuration exists only in the previous revision of the Compose files, and the old image
        # with the new settings is a combination nobody tested: stop here, with the app stopped.
        die 'MySQL or Redis did not become healthy with the new configuration. Inspect: docker compose ps, docker compose logs db redis. Fix the configuration, or return docker-compose.prod.yml, .env and versions.env to the previous revision, then run scripts/deploy.sh again. The application stays stopped.'
    fi
    echo "MySQL or Redis did not become healthy: restarting the previous images ($previous_db, $previous_redis)." >&2
    DB_VERSION=${previous_db#mysql:} REDIS_VERSION=${previous_redis#redis:} dc up -d --wait --wait-timeout 600 --no-deps db redis ||
        die 'The previous images did not start either: inspect the data volumes before anything else.'
    if [ -n "$old_web$old_scheduler" ]; then
        # shellcheck disable=SC2086
        docker start $old_web $old_scheduler >/dev/null 2>&1 || true
        [ -z "$old_web" ] || { wait_healthy "$old_web" && reload_nginx; } || echo 'WARNING: the old web container is not serving; inspect it.' >&2
    fi
    outage=false
    return 1
}

# Decide from the database, always failing closed, before anything is touched.
check_schema() {
    local code=0
    BMH_APP_IMAGE=$image dc run --rm --no-deps -T web python scripts/init_database.py --check || code=$?
    pending=false
    case $code in
        0) echo 'The database already matches this release.' ;;
        10) pending=true ;;
        11) [ "$maintenance" = true ] || die 'Refused: a risky migration. Make it safe (expand/contract and state why in BMH_SAFE_REASON) or deploy with --maintenance.'
            echo 'WARNING: a risky migration runs under --maintenance; the site is down until it finishes.' >&2
            pending=true ;;
        # 13: the database is newer than this image (an older image is deployed). Any other 1 is an error.
        13) code=0
            BMH_APP_IMAGE=$image dc run --rm --no-deps -T web python scripts/init_database.py --check --rollback || code=$?
            case $code in
                0) echo 'Older image on a newer database: it works with the current tables; no migration.' ;;
                12) die 'Refused: this image needs tables or columns the database lacks.' ;;
                *) die "Refused: the database could not be checked (exit $code)." ;;
            esac ;;
        1) die 'Refused: the database could not be checked (see the message above).' ;;
        *) die "Refused: unexpected schema check result (exit $code)." ;;
    esac
}

# ---- Prepare: nothing running is touched yet ----
if [ -z "${BMH_NGINX_IMAGE:-}" ]; then
    BMH_NGINX_IMAGE=$(running_image nginx)
    [ -n "$BMH_NGINX_IMAGE" ] || die 'BMH_NGINX_IMAGE is not set and no nginx container is running to copy it from.'
    export BMH_NGINX_IMAGE
fi
if ! docker image inspect "$image" >/dev/null 2>&1; then
    free=$(df -Pm . | awk 'NR==2 {print $4}')
    [ "${free:-0}" -ge "${BMH_MIN_FREE_MB:-3072}" ] || die "Only ${free:-0} MB free; at least ${BMH_MIN_FREE_MB:-3072} MB are needed to pull the image."
    docker pull "$image"
fi
docker image inspect "$BMH_NGINX_IMAGE" >/dev/null 2>&1 || docker pull "$BMH_NGINX_IMAGE"
release=$(image_release "$image")
compose_config=$(dc config)
echo "Deploying $image (release $release)"

old_web=$(dc ps -q web)
[ "$(printf '%s\n' "$old_web" | grep -c .)" -le 1 ] || die 'More than one web container is running; inspect "docker compose ps" first.'
if [ -z "$old_web" ]; then
    engine=$(docker version -f '{{.Server.Version}}')
    [ "${engine%%.*}" -ge 25 ] || die 'Docker Engine 25 or newer is required.'
fi
# Nginx cannot start without a certificate: supply a short-lived one until Certbot issues the real one.
if [ ! -e nginx/ssl/cert.pem ] && [ ! -L nginx/ssl/cert.pem ]; then
    (umask 077; openssl req -x509 -nodes -days 1 -newkey rsa:2048 -keyout nginx/ssl/key.pem -out nginx/ssl/cert.pem \
        -subj "/CN=$DOMAIN" -addext "subjectAltName=DNS:$DOMAIN" >/dev/null 2>&1)
    chmod 644 nginx/ssl/cert.pem
    touch nginx/ssl/.placeholder
fi
# The marker stays until the HTTPS step installs the real certificate, so a retried deploy checks insecurely too.
[ ! -f nginx/ssl/.placeholder ] || export BMH_SMOKE_INSECURE=1
if [ -z "$(dc ps -q --status running db)" ] || [ -z "$(dc ps -q --status running redis)" ]; then
    dc up -d --wait db redis
fi
db_changed=false redis_changed=false
db_hash_before=$(running_hash db) redis_hash_before=$(running_hash redis)
if data_service_changed db; then db_changed=true; fi
if data_service_changed redis; then redis_changed=true; fi

deploy_app=true
if [ -n "$old_web" ] && [ "$maintenance$db_changed$redis_changed" = falsefalsefalse ] &&
    [ "$(running_image web)" = "$image" ] && [ "$(running_image scheduler)" = "$image" ] &&
    [ "$(health "$old_web")" = healthy ] && [ "$(health "$(dc ps -q scheduler)")" = healthy ]; then
    echo 'This release is already running and healthy; checking the other services.'
    deploy_app=false
fi

if [ "$deploy_app" = true ]; then
    check_schema
    if [ "$pending" = true ] || [ "$db_changed" = true ] || [ "$maintenance" = true ]; then backup_database; fi
    old_scheduler=$(dc ps -q scheduler)
    old_image=$(running_image web)
    web_before=$(dc ps -a -q web)
    if [ -z "$old_web" ] || [ "$maintenance" = true ] || [ "$db_changed" = true ] || [ "$redis_changed" = true ]; then
        # Stop the application (visitors get the maintenance page from Nginx), then start it again.
        outage=true
        dc stop web scheduler
        if [ "$db_changed" = true ] || [ "$redis_changed" = true ]; then update_data_services; fi
        if [ "$pending" = true ]; then migrate_database; fi
        start_attempted=true
        BMH_APP_IMAGE=$image dc up -d --no-deps --force-recreate web
        candidate=$(dc ps -q web)
        wait_healthy "$candidate"
        check_release "$candidate"
        cache_release_assets "$candidate"
        select_upstream "$candidate"
        swapped=true outage=false
        if [ -n "$(dc ps -q --status running nginx)" ]; then reload_nginx; fi
    else
        if [ "$pending" = true ]; then
            [ -z "$old_scheduler" ] || { scheduler_stopped=true; dc stop scheduler; }
            migrate_database
        fi
        # New web beside the old one; the old one keeps serving until the new one is routed and drained.
        start_attempted=true
        BMH_APP_IMAGE=$image dc up -d --no-deps --no-recreate --scale web=2 web
        candidate=$(dc ps -q web | grep -vxF "$old_web" || true)
        [ "$(printf '%s\n' "$candidate" | grep -c .)" -eq 1 ] || die 'Could not identify the new web container.'
        wait_healthy "$candidate"
        check_release "$candidate"
        cache_release_assets "$candidate"
        select_upstream "$candidate"
        candidate_routed=true
        reload_nginx
        drain_nginx
        # From here the new container is the live one: a cancel must not route back to the old one.
        swapped=true
        echo 'Old proxy requests drained; stopping the previous web container.'
        docker stop --time 150 "$old_web" >/dev/null
        docker rm "$old_web" >/dev/null
    fi
    BMH_APP_IMAGE=$image dc up -d --no-deps scheduler
    wait_healthy "$(dc ps -q scheduler)"
fi

# Proxy, phpMyAdmin, Certbot and the log rotator: Compose recreates only what changed.
pma_before=$(dc ps -q phpmyadmin)
dc up -d --no-deps nginx phpmyadmin certbot mysql-slowlog-rotator
# Nginx resolves phpMyAdmin when it loads its configuration: reload after phpMyAdmin was recreated.
[ "$(dc ps -q phpmyadmin)" = "$pma_before" ] || reload_nginx || echo 'WARNING: nginx could not be reloaded; check /admin/phpmyadmin.' >&2
wait_healthy "$(dc ps -q nginx)"

smoke_options=(--fail --silent --show-error --connect-timeout 3 --max-time 10)
[ "${BMH_SMOKE_INSECURE:-}" != 1 ] || smoke_options+=(--insecure)
smoke_ok=false
for _ in $(seq 1 15); do
    if curl "${smoke_options[@]}" --resolve "$DOMAIN:443:127.0.0.1" -D "$STATE/smoke.headers" \
        -o /dev/null "https://$DOMAIN/login" 2>/dev/null &&
        tr -d '\r' < "$STATE/smoke.headers" | grep -iqxF "x-bmh-release: $release"; then
        smoke_ok=true
        break
    fi
    sleep 2
done
rm -f "$STATE/smoke.headers"
[ "$smoke_ok" = true ] || die "Public HTTPS check failed: https://$DOMAIN/login did not serve release $release. The new release is running; inspect nginx and web logs, or deploy an older image."

if [ "$deploy_app" = true ]; then
    # Keep the image just replaced (for a quick rollback) and delete older application images and assets.
    keep=$(for ref in "$image" "$old_image"; do
        [ -z "$ref" ] || docker image inspect -f '{{.Id}}' "$ref" 2>/dev/null || true
    done)
    for id in $(docker image ls -q --no-trunc --filter label=io.bmh.app=true | sort -u); do
        printf '%s\n' "$keep" | grep -qxF "$id" || docker image rm "$id" >/dev/null 2>&1 || true
    done
    { ls -1dt "$STATE"/assets/*/ 2>/dev/null || true; } | tail -n +3 | while IFS= read -r directory; do rm -rf -- "$directory"; done
fi
echo "Deployed release $release ($image)."
