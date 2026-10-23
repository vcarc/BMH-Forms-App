#!/usr/bin/env bash
# Manual blue/green application releases on the established production network.
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"
PROJECT_ROOT=$ROOT
source scripts/lib/production.sh
MODE=${1:-deploy}
case "$MODE" in --help|-h) echo "Usage: $0 [--rollback|--compatible-migrations]"; exit 0;; deploy|--initialize|--rollback|--compatible-migrations) ;; *) echo "Usage: $0 [--initialize|--rollback|--compatible-migrations]" >&2; exit 2;; esac
[ "$#" -le 1 ] || exit 2
load_production_secrets
compose -f docker-compose.prod.yml config --quiet
STATE=$ROOT/.deploy
mkdir -p "$STATE/routing" "$STATE/assets"
# Nginx workers need to traverse these read-only bind mounts even with umask 077.
chmod 755 "$STATE/routing" "$STATE/assets"
if [ "$MODE" = --initialize ] && [ -f "$STATE/lock/pid" ] && [ "$(cat "$STATE/lock/pid")" = "$$" ]; then
    : # exec from bootstrap retains the same PID and lock ownership.
elif ! mkdir "$STATE/lock" 2>/dev/null; then
    echo 'Another release owns .deploy/lock; inspect it before retrying.' >&2; exit 1
fi
echo $$ > "$STATE/lock/pid"
trap 'release_deployment_lock "$STATE"' EXIT
project=${COMPOSE_PROJECT_NAME:-$(basename "$ROOT" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-')}
[[ "$project" =~ ^[a-z0-9][a-z0-9_-]*$ ]] || exit 2
old_id= old_image= old_container= prev_id= prev_image= prev_container=
[ ! -f "$STATE/active" ] || read -r old_id old_image old_container < "$STATE/active"
[ ! -f "$STATE/previous" ] || read -r prev_id prev_image prev_container < "$STATE/previous"
validate_id() { [[ "$1" =~ ^[a-z0-9][a-z0-9_-]*$ ]] && [ "$1" != latest ]; }
for identity in "$old_id" "$prev_id"; do [ -z "$identity" ] || validate_id "$identity" || exit 2; done
candidate= image= id= builder= builder_finished=false route_written=false committed=false scheduler_changed=false original_scheduler_image=
route_before=$STATE/routing/before.conf.saved
[ ! -f "$STATE/routing/active.conf" ] || cp "$STATE/routing/active.conf" "$route_before"
# Saved routing is deliberately outside *.conf includes; nginx includes one file only.
cleanup() {
    status=$?
    local candidate_safe=true
    trap - EXIT INT TERM
    if [ "$committed" != true ] && [ "$route_written" = true ]; then
        if [ -f "$route_before" ]; then cp "$route_before" "$STATE/routing/active.conf"; else cp nginx/prod/default-routing.conf "$STATE/routing/active.conf"; fi
        if compose -f docker-compose.prod.yml exec -T nginx nginx -t && compose -f docker-compose.prod.yml exec -T nginx nginx -s reload; then
            drain || candidate_safe=false
        else
            candidate_safe=false
            status=1
        fi
        [ "$candidate_safe" = true ] || echo 'WARNING: proxy recovery/draining needs attention; candidate retained.' >&2
    fi
    if [ "$committed" != true ] && [ "$scheduler_changed" = true ]; then
        if [ -n "$old_id" ]; then
            BMH_APP_IMAGE=$old_image STATIC_FILE_VERSION=$old_id compose -f docker-compose.prod.yml up -d --no-deps --force-recreate scheduler || status=1
        elif [ -n "$original_scheduler_image" ]; then
            BMH_APP_IMAGE=$original_scheduler_image compose -f docker-compose.prod.yml up -d --no-deps --force-recreate scheduler || status=1
        else
            compose -f docker-compose.prod.yml stop scheduler || status=1
            compose -f docker-compose.prod.yml rm -f scheduler || status=1
        fi
    fi
    if [ "$committed" != true ] && [ "$candidate_safe" = true ] && [ -n "$candidate" ] && [ "$candidate" != "$old_container" ]; then
        docker logs --tail 200 "$candidate" > "$STATE/last-failed-release.log" 2>&1 || true
        docker stop --time 150 "$candidate" >/dev/null 2>&1 || true
        if [ "$MODE" != --rollback ]; then docker rm "$candidate" >/dev/null 2>&1 || true; fi
    fi
    if [ "$committed" != true ] && [ "$candidate_safe" = true ] && [ "$MODE" != --rollback ] && [ -n "$image" ]; then
        docker image rm "$image" >/dev/null 2>&1 || true
        [ -z "$id" ] || rm -rf -- "$STATE/assets/$id"
    fi
    if [ "$committed" != true ] && [ -n "$builder" ] && [ "$builder_finished" != true ]; then
        finish_release_build "$builder" >/dev/null || echo 'WARNING: failed-build cleanup needs attention.' >&2
    fi
    rm -f "$route_before"
    release_deployment_lock "$STATE" || true
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT TERM
wait_app() {
    local name=$1 count
    for ((count=0; count<${BMH_READY_TIMEOUT:-120}; count++)); do
        if docker exec "$name" curl -fsS http://127.0.0.1:5000/health >/dev/null 2>&1; then return 0; fi
        sleep 1
    done
    echo "Candidate failed readiness: $name" >&2; return 1
}
drain() {
    local count workers
    for ((count=0; count<330; count++)); do
        workers=$(compose -f docker-compose.prod.yml exec -T nginx ps -o args) || return 1
        if ! printf '%s\n' "$workers" | grep -q 'nginx: worker process is shutting down'; then return 0; fi
        sleep 1
    done
    echo 'Old proxy workers are still draining; leaving the old app available.' >&2; return 1
}
retire_inactive_apps() {
    local active=$1 active_container container managed legacy identity
    active_container=$(docker inspect -f '{{.Id}}' "$active") || return 1
    # Stop project-owned releases, keeping their containers/images for rollback.
    managed=$(docker ps -q --no-trunc --filter "label=io.bmh.release.project=$project" --filter label=io.bmh.release.id) || return 1
    for container in $managed; do
        [ "$container" = "$active_container" ] && continue
        docker stop --time 150 "$container" >/dev/null || return 1
    done
    # A delayed first cutover can also leave the original Compose web running.
    legacy=$(compose -f docker-compose.prod.yml ps -q web) || return 1
    for container in $legacy; do
        identity=$(docker inspect -f '{{.Id}}' "$container") || return 1
        [ "$identity" = "$active_container" ] && continue
        docker stop --time 150 "$container" >/dev/null || return 1
    done
}

write_route() {
    local id=$1 name=$2 other=${3:-}
    {
        echo "upstream flask_app { server $name:5000; keepalive 32; }"
        echo "map \$host \$bmh_release { default $id; }"
        echo "map \$arg_v \$bmh_static_root {"
        echo " default /srv/bmh-releases/$id;"
        echo " $id /srv/bmh-releases/$id;"
        [ -z "$other" ] || echo " $other /srv/bmh-releases/$other;"
        echo '}'
        echo 'map $uri $bmh_asset_allowed {'
        echo ' default 0;'
        echo " ~^/static/releases/$id/ 1;"
        [ -z "$other" ] || echo " ~^/static/releases/$other/ 1;"
        echo '}'
    } > "$STATE/routing/active.conf.new"
    mv "$STATE/routing/active.conf.new" "$STATE/routing/active.conf"
}
probe() {
    local id=$1 count
    local options=(--fail --silent --show-error)
    if [ "$MODE" = --initialize ] && [ "${BMH_INITIAL_INSECURE:-}" = 1 ]; then options+=(--insecure); fi
    for ((count=0; count<20; count++)); do
        if curl "${options[@]}" --connect-timeout 3 --max-time 10 \
            --resolve "$DOMAIN:443:127.0.0.1" -D "$STATE/probe.headers" "https://$DOMAIN/login" >/dev/null 2>&1 && \
            tr -d '\r' < "$STATE/probe.headers" | grep -iq "^x-bmh-release: $id$"; then return 0; fi
        sleep 1
    done
    echo 'HTTPS cutover verification failed.' >&2; return 1
}
# A prior interrupted drain must finish before a third app can be introduced.
if [ -n "$old_id" ]; then
    # Failed proxy recovery can leave live workers on a different release.
    # Confirm the recorded active route before stopping any other container.
    probe "$old_id" || exit 1
    drain || exit 1
    retire_inactive_apps "$old_container" || { echo 'Inactive app retirement failed; refusing another release.' >&2; exit 1; }
fi
if [ "$MODE" = --rollback ]; then
    [ -n "$prev_id" ] || { echo 'No previous release is retained.' >&2; exit 1; }
    id=$prev_id image=$prev_image candidate=$prev_container
    # Old-image validation refuses schema divergence rather than undoing data.
    BMH_APP_IMAGE=$image compose -f docker-compose.prod.yml run --rm --no-deps -T web python scripts/init_database.py --validate-only
    assert_release_memory
    docker start "$candidate" >/dev/null
else
    assert_release_memory
    assert_release_disk "$ROOT"
    id=${BMH_RELEASE_ID:-$(git rev-parse --short=12 HEAD 2>/dev/null || echo release)-$(date +%Y%m%d%H%M%S)-$$}
    validate_id "$id" || exit 2
    [ "$id" != "$old_id" ] && [ "$id" != "$prev_id" ] || { echo 'Release ID is already retained; choose a new ID.' >&2; exit 2; }
    release_image=bmh-$project-app:$id
    if docker image inspect "$release_image" >/dev/null 2>&1; then echo 'Release tag already exists; choose a new ID.' >&2; exit 2; fi
    image=$release_image
    builder=bmh-$project
    prepare_release_builder "$builder" "$STATE"
    docker buildx build --builder "$builder" --load --label "io.bmh.release.project=$project" -t "$image" -f Dockerfile.prod .
    finish_release_build "$builder"
    builder_finished=true
    export BMH_APP_IMAGE=$image STATIC_FILE_VERSION=$id
    if ! compose -f docker-compose.prod.yml run --rm --no-deps -T web python scripts/init_database.py --validate-only; then
        if [ "$MODE" != --compatible-migrations ]; then
            echo 'Schema validation failed. Inspect the error. For reviewed backward-compatible migrations, rerun with --compatible-migrations; otherwise use a maintenance window.' >&2
            exit 1
        fi
    fi
    # Keep HTTP workers serving. Migration compatibility must be reviewed explicitly.
    if [ -z "$old_id" ]; then
        original_scheduler=$(compose -f docker-compose.prod.yml ps -q scheduler)
        [ -z "$original_scheduler" ] || original_scheduler_image=$(docker inspect -f '{{.Config.Image}}' "$original_scheduler")
    fi
    scheduler_changed=true
    compose -f docker-compose.prod.yml stop scheduler
    BMH_DEPLOY_LOCK_PID=$$ BMH_RELEASE_DEPLOYMENT=1 bash scripts/run_migrations_safe.sh
    assert_release_memory
    candidate=bmh-$project-$id
    compose -f docker-compose.prod.yml run -d --no-deps --name "$candidate" \
        --label "io.bmh.release.project=$project" --label "io.bmh.release.id=$id" \
        -e STATIC_FILE_VERSION="$id" -e BMH_VERSIONED_ASSETS=true web >/dev/null
    docker update --restart unless-stopped "$candidate" >/dev/null
    wait_app "$candidate"
    mkdir -p "$STATE/assets/$id"
    docker cp "$candidate:/app/app/static/." "$STATE/assets/$id/"
    chmod -R a+rX "$STATE/assets/$id"
fi
wait_app "$candidate"
# Compose may partially replace the scheduler before reporting a failure.
scheduler_changed=true
BMH_APP_IMAGE=$image STATIC_FILE_VERSION=$id compose -f docker-compose.prod.yml up -d --no-deps --force-recreate scheduler
scheduler_id=$(compose -f docker-compose.prod.yml ps -q scheduler)
for ((i=0; i<120; i++)); do
    [ "$(docker inspect -f '{{.State.Health.Status}}' "$scheduler_id")" != healthy ] || break
    sleep 1
done
[ "$(docker inspect -f '{{.State.Health.Status}}' "$scheduler_id")" = healthy ]
route_written=true
write_route "$id" "$candidate" "$old_id"
if [ "$MODE" = --initialize ]; then
    # One-time transition: the old proxy must acquire the new read-only mounts.
    compose -f docker-compose.prod.yml up -d --no-deps --force-recreate nginx
else
    compose -f docker-compose.prod.yml exec -T nginx nginx -t
    compose -f docker-compose.prod.yml exec -T nginx nginx -s reload
fi
probe "$id"
if [ -n "$old_id" ]; then printf '%s %s %s\n' "$old_id" "$old_image" "$old_container" > "$STATE/previous.new"; mv "$STATE/previous.new" "$STATE/previous"; fi
printf '%s %s %s\n' "$id" "$image" "$candidate" > "$STATE/active.new"
mv "$STATE/active.new" "$STATE/active"
committed=true
if drain; then
    retire_inactive_apps "$candidate"
    # Scope retirement to this project and protect both retained releases.
    for container in $(docker ps -aq --no-trunc --filter "label=io.bmh.release.project=$project" --filter label=io.bmh.release.id); do
        [ "$container" = "$(docker inspect -f '{{.Id}}' "$candidate")" ] && continue
        [ -z "$old_container" ] || [ "$container" != "$(docker inspect -f '{{.Id}}' "$old_container")" ] || continue
        docker stop --time 150 "$container" >/dev/null
        docker rm "$container" >/dev/null
    done
    for tag in $(docker image ls --filter "label=io.bmh.release.project=$project" --format '{{.Repository}}:{{.Tag}}' | grep -v '<none>'); do
        [ "$tag" = "$image" ] || [ "$tag" = "$old_image" ] || docker image rm "$tag" >/dev/null
    done
    for directory in "$STATE/assets"/*; do
        [ -d "$directory" ] || continue
        asset_id=${directory##*/}
        [ "$asset_id" = "$id" ] || [ "$asset_id" = "$old_id" ] || rm -rf -- "$directory"
    done
fi
echo "Release ready: $id (previous: ${old_id:-none}). Current and previous releases are retained."
# The application is already committed and healthy. An operations refresh must
# not roll it back or turn an intentionally paused schedule back on.
if ! refresh_installed_backup_units; then
    echo 'WARNING: application release succeeded, but backup unit refresh needs attention. Run ./deploy.sh --setup-backups to refresh units.' >&2
fi
