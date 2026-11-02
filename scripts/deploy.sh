#!/usr/bin/env bash
# Deploy one application image with a rolling swap of the web container.
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: scripts/deploy.sh IMAGE|--rollback [--compatible-migrations|--maintenance]

  IMAGE        Registry image to deploy (commit tag or @sha256 digest), e.g. from CI.
  --rollback   Redeploy the previously deployed image.

Schema changes stop the deploy unless one of these is given:
  --compatible-migrations  Migrate while the old release keeps serving
                           (backward-compatible changes only). With --rollback:
                           confirm the previous release works with the current schema.
  --maintenance            Stop the application, migrate, then start the new release.
EOF
}

source_arg= migrations=
while [ "$#" -gt 0 ]; do
    case "$1" in
        --help|-h) usage; exit 0 ;;
        --compatible-migrations|--maintenance)
            [ -z "$migrations" ] || { usage >&2; exit 2; }
            migrations=$1 ;;
        --rollback) [ -z "$source_arg" ] || { usage >&2; exit 2; }; source_arg=$1 ;;
        -*) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
        *) [ -z "$source_arg" ] || { usage >&2; exit 2; }; source_arg=$1 ;;
    esac
    shift
done
[ -n "$source_arg" ] || { usage >&2; exit 2; }
if [ "$source_arg" = --rollback ] && [ "$migrations" = --maintenance ]; then
    echo 'Rollback never migrates; --maintenance does not apply.' >&2; exit 2
fi

PROJECT_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$PROJECT_ROOT"
source scripts/lib/deployment.sh
STATE=$PROJECT_ROOT/.deploy
dc() { compose -f docker-compose.prod.yml "$@"; }

mkdir -p "$STATE/routing"
chmod 755 "$STATE/routing"
if ! mkdir "$STATE/lock" 2>/dev/null; then
    echo 'Another deployment or backup owns .deploy/lock; inspect it before retrying.' >&2
    exit 1
fi
echo $$ > "$STATE/lock/pid"

old_web=
candidate= candidate_routed=false swapped=false rolling=false current_image=
scheduler_stopped=false scheduler_restarted=false old_scheduler_image=
migration_started=false migration_finished=false
web_start_attempted=false web_before=
draining_workers=
memory_watch_pid=
cleanup() {
    local status=$?
    trap - EXIT INT TERM
    stop_memory_watch || true
    if [ "$status" -ne 0 ]; then
        if [ "$web_start_attempted" = true ] && [ "$swapped" != true ]; then
            # Compose may have created a container before failing or being interrupted.
            # Discover by set difference, including stopped containers; never remove
            # a web container that existed before this attempt.
            safe_cleanup=true
            if [ "$candidate_routed" = true ] && [ -n "$old_web" ]; then
                if ! select_upstream "$old_web" || ! reload_nginx || ! drain_nginx; then
                    safe_cleanup=false
                    echo 'Proxy recovery needs inspection; candidate and lock retained.' > "$STATE/lock/retain"
                fi
            fi
            if [ "$safe_cleanup" = true ] && created=$(dc ps -a -q web); then
                for extra in $created; do
                    printf '%s\n' "$web_before" | grep -qxF "$extra" && continue
                    docker logs --tail 200 "$extra" >> "$STATE/last-failed-deploy.log" 2>&1 || true
                    docker stop --time 30 "$extra" >/dev/null 2>&1 || true
                    docker rm "$extra" >/dev/null 2>&1 || true
                done
            else
                echo 'Could not inspect partial scale-up; lock retained for container inspection.' > "$STATE/lock/retain"
            fi
            if [ "$rolling" != true ] && [ -n "$current_image" ]; then
                echo "Restore service after inspection: scripts/deploy.sh $current_image" >&2
            fi
        fi
        if [ "$migration_started" = true ] && [ "$migration_finished" != true ]; then
            echo 'Migration failed. Nothing was restarted: inspect the migration log and schema first.' >&2
            echo 'The scheduler stays stopped; with --maintenance the web container does too.' >&2
        elif [ "$scheduler_stopped" = true ] && [ "$scheduler_restarted" != true ] && [ -n "$old_scheduler_image" ]; then
            BMH_APP_IMAGE=$old_scheduler_image dc up -d --no-deps --force-recreate scheduler >/dev/null 2>&1 ||
                echo 'WARNING: could not restart the previous scheduler; start it manually.' >&2
        fi
        echo 'Deployment FAILED.' >&2
    fi
    release_deployment_lock "$STATE" || true
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

wait_healthy() {
    local container=$1 status= waited
    for ((waited = 0; waited < ${BMH_READY_TIMEOUT:-180}; waited += 2)); do
        status=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$container") || return 1
        case "$status" in
            healthy) return 0 ;;
            unhealthy|exited|dead) break ;;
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

reload_nginx() {
    # Reload is asynchronous: capture the old generation before signalling it.
    # Looking only for a "shutting down" description can race signal handling.
    draining_workers=$(dc exec -T nginx ps -o pid,args | awk '$2 == "nginx:" && $3 == "worker" && $4 == "process" {print $1}') || return 1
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
    local count workers pid pending
    for ((count=0; count<330; count++)); do
        workers=$(dc exec -T nginx ps -o pid,args | awk '$2 == "nginx:" && $3 == "worker" && $4 == "process" {print $1}') || return 1
        pending=false
        for pid in $draining_workers; do
            if printf '%s\n' "$workers" | grep -qxF "$pid"; then pending=true; break; fi
        done
        [ "$pending" = true ] || return 0
        sleep 1
    done
    echo 'Proxy requests are still draining; old app must remain running.' >&2
    return 1
}

load_secrets
dc config --quiet

previous_image= current_release= previous_release=
[ ! -f "$STATE/current-image" ] || read -r current_image < "$STATE/current-image"
[ ! -f "$STATE/previous-image" ] || read -r previous_image < "$STATE/previous-image"
[ ! -f "$STATE/current-release" ] || read -r current_release < "$STATE/current-release"
[ ! -f "$STATE/previous-release" ] || read -r previous_release < "$STATE/previous-release"
if [ -z "$current_release" ] && [ -n "$current_image" ]; then current_release=$(image_release "$current_image"); fi
if [ -z "$current_release" ] && [ -f "$STATE/active" ]; then read -r current_release _ < "$STATE/active"; fi
if [ -z "$previous_release" ] && [ -n "$previous_image" ]; then previous_release=$(image_release "$previous_image"); fi

case "$source_arg" in
    --rollback)
        [ -n "$previous_image" ] || { echo 'No previous image is recorded; nothing to roll back to.' >&2; exit 1; }
        image=$previous_image ;;
    *)
        image=$source_arg ;;
esac
if ! docker image inspect "$image" >/dev/null 2>&1; then
    assert_release_disk "$PROJECT_ROOT"
    docker pull "$image"
fi
release=$(image_release "$image")
if [ -n "${BMH_NGINX_IMAGE:-}" ]; then
    if [ "$source_arg" = --rollback ] && [ -f "$STATE/previous-nginx-image" ]; then
        read -r BMH_NGINX_IMAGE < "$STATE/previous-nginx-image"
        export BMH_NGINX_IMAGE
    fi
    docker image inspect "$BMH_NGINX_IMAGE" >/dev/null 2>&1 || docker pull "$BMH_NGINX_IMAGE"
fi
if [ ! -f "$STATE/current-image" ] || [ -f "$STATE/active" ]; then
    engine=$(docker version -f '{{.Server.Version}}')
    [ "${engine%%.*}" -ge 25 ] || { echo 'Docker Engine 25 or newer is required.' >&2; exit 1; }
    mkdir -p logs backups nginx/ssl
    if ! mkdir -p nginx/certbot/.well-known/acme-challenge 2>/dev/null; then
        # Earlier certbot runs may have left root-owned directories.
        sudo mkdir -p nginx/certbot/.well-known/acme-challenge
        sudo chown -R "$(id -un):$(id -gn)" nginx/certbot
    fi
    chmod 755 logs backups nginx/ssl nginx/certbot nginx/certbot/.well-known nginx/certbot/.well-known/acme-challenge

    # Inspect Certbot-owned files as root inside its container.
    certificate_state=$(prepare_bootstrap_certificate "$DOMAIN")
    temporary_certificate=false
    if [ "$certificate_state" = temporary ]; then temporary_certificate=true; fi
    mkdir -p "$STATE/assets"
    chmod 755 "$STATE/assets"
    # Keep the legacy proxy image and routing files available for recovery.
    if [ -f "$STATE/active" ] && [ ! -f "$STATE/legacy-recovery/proxy-image" ]; then
        legacy_proxy=$(dc ps -a -q nginx)
        if [ -n "$legacy_proxy" ]; then
            mkdir -p "$STATE/legacy-recovery"
            docker image tag "$(docker inspect -f '{{.Image}}' "$legacy_proxy")" bmh-legacy-proxy:recovery
            printf '%s\n' bmh-legacy-proxy:recovery > "$STATE/legacy-recovery/proxy-image"
        fi
    fi

    # Planned downtime may stop legacy services, but never destroy their recovery
    # resources before the replacement has passed its public smoke check.
    if [ -f "$STATE/active" ]; then
        echo 'Pausing the previous release layout; recovery images, records and assets are retained.'
        for record in active previous; do
            [ -f "$STATE/$record" ] || continue
            read -r _ _ container < "$STATE/$record"
            [ -z "${container:-}" ] || docker stop --time 150 "$container" >/dev/null
        done
        # Recreate only the proxy to attach the new asset mount. Keep legacy app
        # containers/images and routing files for supervised recovery if cutover fails.
        dc rm -s -f nginx
    fi
    if [ "$temporary_certificate" = true ]; then export BMH_SMOKE_INSECURE=1; fi
fi
echo "Deploying $image (release $release)"

old_web=$(dc ps -q web)
if [ "$(printf '%s\n' "$old_web" | grep -c .)" -gt 1 ]; then
    echo 'More than one web container is running; inspect "docker compose -f docker-compose.prod.yml ps" first.' >&2
    exit 1
fi
rolling=true
if [ -z "$old_web" ] || [ "$migrations" = --maintenance ]; then rolling=false; fi
if [ "$rolling" = true ]; then assert_release_memory; fi

if [ -z "$(dc ps -q --status running db)" ] || [ -z "$(dc ps -q --status running redis)" ]; then
    dc up -d --wait db redis
fi

old_scheduler=$(dc ps -q scheduler)
if [ -n "$old_scheduler" ]; then
    old_scheduler_image=$(docker inspect -f '{{.Config.Image}}' "$old_scheduler")
    scheduler_stopped=true
    dc stop scheduler
fi

if BMH_APP_IMAGE=$image dc run --rm --no-deps -T web python scripts/init_database.py --validate-only; then
    echo 'Schema already matches this release; no migration needed.'
elif [ "$source_arg" = --rollback ]; then
    if [ "$migrations" != --compatible-migrations ]; then
        echo 'The previous release does not match the current schema. Rollback never undoes migrations.' >&2
        echo 'If that release is known to work with this schema (expand/contract), rerun with --compatible-migrations.' >&2
        exit 1
    fi
    echo 'Rolling back across a schema difference, as confirmed by --compatible-migrations.'
elif [ -z "$migrations" ]; then
    echo 'This release needs schema changes (or validation failed; see above).' >&2
    echo 'Review the migrations, then rerun with --compatible-migrations (old release keeps serving;' >&2
    echo 'backward-compatible changes only) or --maintenance (planned downtime).' >&2
    exit 1
else
    if [ "$migrations" = --maintenance ] && [ -n "$old_web" ]; then dc stop web; fi
    migration_started=true
    BMH_APP_IMAGE=$image BMH_DEPLOY_LOCK_PID=$$ bash scripts/migrate_database.sh
    migration_finished=true
fi

web_before=$(dc ps -a -q web)
web_start_attempted=true
if [ "$rolling" = true ]; then
    start_memory_watch
    BMH_APP_IMAGE=$image dc up -d --no-deps --no-recreate --scale web=2 web
    candidate=$(dc ps -q web | grep -vxF "$old_web" || true)
    [ "$(printf '%s\n' "$candidate" | grep -c .)" -eq 1 ] || { echo 'Could not identify the new web container.' >&2; exit 1; }
    wait_healthy "$candidate"
    check_release "$candidate"
    cache_release_assets "$candidate" "$release"
    select_upstream "$candidate"
    candidate_routed=true
    reload_nginx
    drain_nginx
    echo 'Old proxy requests drained; stopping the previous web container.'
    docker stop --time 150 "$old_web" >/dev/null
    swapped=true
    docker rm "$old_web" >/dev/null
    stop_memory_watch
else
    BMH_APP_IMAGE=$image dc up -d --no-deps --force-recreate web
    candidate=$(dc ps -q web)
    wait_healthy "$candidate"
    check_release "$candidate"
    cache_release_assets "$candidate" "$release"
    select_upstream "$candidate"
    swapped=true
fi

if [ "$image" != "$current_image" ]; then
    # Keep the previous app and proxy paired even if the final public check fails.
    if [ -n "${BMH_NGINX_IMAGE:-}" ] && [ -f "$STATE/current-nginx-image" ]; then
        cp "$STATE/current-nginx-image" "$STATE/previous-nginx-image"
    fi
    if [ -n "$current_image" ]; then
        previous_image=$current_image
        printf '%s\n' "$previous_image" > "$STATE/previous-image.new"
        mv "$STATE/previous-image.new" "$STATE/previous-image"
    fi
    if [ -n "$current_release" ]; then
        previous_release=$current_release
        printf '%s\n' "$previous_release" > "$STATE/previous-release.new"
        mv "$STATE/previous-release.new" "$STATE/previous-release"
    fi
    printf '%s\n' "$image" > "$STATE/current-image.new"
    mv "$STATE/current-image.new" "$STATE/current-image"
fi
printf '%s\n' "$release" > "$STATE/current-release.new"
mv "$STATE/current-release.new" "$STATE/current-release"

BMH_APP_IMAGE=$image dc up -d --no-deps --force-recreate scheduler
scheduler_restarted=true
wait_healthy "$(dc ps -q scheduler)"

if [ -n "$(dc ps -q --status running nginx)" ]; then
    [ "$rolling" = true ] || reload_nginx
else
    # First start: proxy, certificate renewal and the remaining services.
    BMH_APP_IMAGE=$image dc up -d --no-recreate
fi

if [ -n "${BMH_NGINX_IMAGE:-}" ]; then
    proxy=$(dc ps -q nginx)
    actual=$(docker inspect -f '{{.Config.Image}}' "$proxy")
    if [ "$actual" != "$BMH_NGINX_IMAGE" ]; then
        dc up -d --no-build --no-deps nginx
        wait_healthy "$(dc ps -q nginx)"
    fi
fi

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
if [ "$smoke_ok" != true ]; then
    echo "Public HTTPS check failed: https://$DOMAIN/login did not serve release $release." >&2
    echo 'The new release is running. Inspect nginx/web logs, or roll back: scripts/deploy.sh --rollback' >&2
    exit 1
fi

if [ -n "${BMH_NGINX_IMAGE:-}" ]; then
    printf '%s\n' "$BMH_NGINX_IMAGE" > "$STATE/current-nginx-image"
fi

# Keep only the current and previous application images.
keep=$(for ref in "$image" "$previous_image"; do [ -z "$ref" ] || docker image inspect -f '{{.Id}}' "$ref" 2>/dev/null || true; done)
for id in $(docker image ls -q --no-trunc --filter label=io.bmh.app=true | sort -u); do
    printf '%s\n' "$keep" | grep -qxF "$id" || docker image rm "$id" >/dev/null 2>&1 || true
done

prune_release_assets "$release" "$previous_release"
# Archive legacy metadata only after the new release has passed verification.
# Stopped legacy containers, proxy routing and images remain for operator recovery;
# retirement is an explicit post-cutover task, not part of bootstrap failure cleanup.
if [ -f "$STATE/active" ]; then
    mkdir -p "$STATE/legacy-recovery"
    for record in active previous; do
        [ ! -f "$STATE/$record" ] || mv "$STATE/$record" "$STATE/legacy-recovery/$record"
    done
fi

echo "Deployed release $release ($image). Previous: ${previous_image:-none}."
