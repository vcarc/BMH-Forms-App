#!/usr/bin/env bash
# Shared by the host scripts of a release (deploy, backup, restore, create_admin, renew-certificate, server-maintenance). Sourced, never run.
# Not used by scripts/server-update.sh, which runs as root from a root-owned copy and sources nothing from the release.
#
# Where things are:
#   RELEASE  the release folder of the script that sources this (a physical path, never through the `current` link): scripts, docker-compose.prod.yml,
#            versions.env, deploy/. Installed layout: ROOT/releases/<revision>, written once and never changed.
#   ROOT     the stable folder every release shares: .env, .deploy (STATE), nginx/tls, nginx/certbot, the `current` link to the active release.
#            In a plain checkout (development, tests) RELEASE and ROOT are the same folder.
#   Compose  one project, `bmh-forms-app` (name: in docker-compose.prod.yml), so every release finds the same containers and volumes.
#            The Compose file comes from RELEASE; relative paths in it (./.deploy, ./nginx) are relative to ROOT (--project-directory).

die() { echo "$*" >&2; exit 1; }

# Call once, first: sets RELEASE, ROOT and STATE from the location of the script that sources this file.
bmh_locate() {
    RELEASE=$(cd "$(dirname "${BASH_SOURCE[1]}")/.." && pwd -P)
    if [ "$(basename "$(dirname "$RELEASE")")" = releases ]; then
        ROOT=$(dirname "$(dirname "$RELEASE")")
    else
        ROOT=$RELEASE
    fi
    STATE=$ROOT/.deploy
    # docker-compose.prod.yml gives web its seccomp profile from the release, not from the shared folder.
    export BMH_RELEASE_DIR=$RELEASE
}

# Compose for this release. The file list is the release's plus the logging override Configure writes (when present).
bmh_compose_files() {
    COMPOSE_FILE=$RELEASE/docker-compose.prod.yml
    if [ -f "$STATE/compose.logging.yml" ]; then COMPOSE_FILE+=:$STATE/compose.logging.yml; fi
    export COMPOSE_FILE
}

# The Compose project (name: in docker-compose.prod.yml); COMPOSE_PROJECT_NAME only overrides it for tests. Compose labels are lower case.
bmh_project() { printf '%s' "${COMPOSE_PROJECT_NAME:-bmh-forms-app}" | tr '[:upper:]' '[:lower:]'; }

# While the application is stopped on purpose (a maintenance deploy, a restore) Nginx's upstream names no container: it then starts and answers 502,
# which its configuration turns into the maintenance page, even after a reboot (a stopped container's name no longer resolves). deploy.sh writes the
# real container back (select_upstream) when it starts the application again. The same file the rolling deploy rewrites; nothing else is involved.
bmh_route_to_maintenance() {
    # Each step is checked: callers run this from a condition, where set -e does not apply.
    mkdir -p "$STATE/routing" &&
        printf 'server 127.0.0.1:5000;\n' > "$STATE/routing/web.conf.new" &&
        chmod 644 "$STATE/routing/web.conf.new" &&
        mv "$STATE/routing/web.conf.new" "$STATE/routing/web.conf" || return 1
}

dc() { docker compose --project-directory "$ROOT" --env-file "$RELEASE/versions.env" --env-file "$ROOT/.env" "$@"; }

# For one-off commands: run the image the web container runs now.
bmh_use_running_web_image() {
    local web
    web=$(dc ps -q web)
    web=${web%%$'\n'*}
    [ -n "$web" ] || die 'No web container is running; deploy first.'
    BMH_APP_IMAGE=$(docker inspect -f '{{.Config.Image}}' "$web")
    # And with the password files it has: newer ones may be configured but not applied yet (a deferred deploy).
    DB_CONFIG_REVISION=$(docker inspect -f '{{index .Config.Labels "io.bmh.db-revision"}}' "$web")
    REDIS_CONFIG_REVISION=$(docker inspect -f '{{index .Config.Labels "io.bmh.redis-revision"}}' "$web")
    export BMH_APP_IMAGE DB_CONFIG_REVISION REDIS_CONFIG_REVISION
}

# The domain Nginx answers for (Configure writes it to .env); the checks below reach Nginx through this host's own loopback address with it.
bmh_read_domain() { sed -n "s/^DOMAIN=[\"']\{0,1\}\([A-Za-z0-9.-]*\)[\"']\{0,1\}$/\1/p" "$ROOT/.env"; }

# ---- Nginx: reload, and proof of what it serves ----
# Reload is asynchronous: capture the old generation of workers before signalling, and wait for them (drain_nginx) before relying on the new configuration.
draining_workers=''
worker_pids() { dc exec -T nginx ps -o pid,args | awk '$2 == "nginx:" && $3 == "worker" && $4 == "process" {print $1}'; }

reload_nginx() {
    draining_workers=$(worker_pids) || return 1
    dc exec -T nginx nginx -t && dc exec -T nginx nginx -s reload
}

drain_nginx() {
    local count workers pid
    for ((count = 0; count < 330; count++)); do
        workers=$(worker_pids) || return 1
        for pid in $draining_workers; do
            if grep -qxF "$pid" <<< "$workers"; then sleep 1; continue 2; fi
        done
        return 0
    done
    echo 'Proxy requests are still draining; old app must remain running.' >&2
    return 1
}

# The marker nginx/tls/.placeholder is written only by the Ansible task that makes the placeholder certificate, and holds that certificate's public key as curl
# names it (sha256//base64). renew-certificate.sh removes it once a trusted certificate has been served, but a marker can outlive that, so it only ever means
# "this is the key of the placeholder": it never switches verification off by itself.
bmh_placeholder_pin() {
    local pin=''
    [ ! -f "$ROOT/nginx/tls/.placeholder" ] || pin=$(head -n 1 "$ROOT/nginx/tls/.placeholder")
    [[ $pin =~ ^sha256//[A-Za-z0-9+/]{43}=$ ]] && printf '%s' "$pin"
}

# curl to Nginx on this host; the arguments are the request. The name is pinned to the loopback address and the certificate is verified.
# Only when that fails because the certificate cannot be authenticated (exit 60) and the marker holds the placeholder's key is the request repeated without the
# chain and name checks, pinned to exactly that key: a trusted certificate never gets here (a stale marker beside it changes nothing), and any other certificate,
# real or self-signed, expired or for another name, still fails with curl's own reason.
bmh_public_curl() {
    local pin status=0
    local options=(--silent --show-error --connect-timeout 3 --max-time 10 --resolve "$DOMAIN:443:127.0.0.1")
    curl "${options[@]}" "$@" || status=$?
    [ "$status" -eq 60 ] || return "$status"
    pin=$(bmh_placeholder_pin) || return "$status"
    curl "${options[@]}" --insecure --pinnedpubkey "$pin" "$@"
}

# What a visitor gets for /login, asked of Nginx on this host: status line and headers go to the file $1.
bmh_probe_public() {
    bmh_public_curl -D "$1" -o /dev/null "https://$DOMAIN/login" 2> "$STATE/probe.error"
}

# True when Nginx itself answers with the maintenance page: HTTP 503 with Retry-After and without X-BMH-Release (only the application sends that header).
# A request is the proof: a successful reload only says the configuration was accepted, and a stale upstream address can still reach something else.
maintenance_page_served() {
    local headers="$STATE/maintenance.headers" status
    for _ in $(seq 1 "${BMH_SMOKE_ATTEMPTS:-15}"); do
        if bmh_probe_public "$headers"; then
            status=$(sed -n '1s/^HTTP\/[0-9.]* \([0-9]*\).*/\1/p' "$headers" | tr -d '\r')
            # grep reads the file itself: a pipe into grep -q can die of SIGPIPE, and pipefail would turn that into a wrong answer (negated, a false "served").
            if [ "$status" = 503 ] && grep -iq '^retry-after:' "$headers" && ! grep -iq '^x-bmh-release:' "$headers"; then
                rm -f "$headers" "$STATE/probe.error"
                return 0
            fi
        fi
        sleep 2
    done
    rm -f "$headers"
    # Why the last request failed (a certificate that is not trusted, a refused connection), so the failure does not have to be guessed.
    [ ! -s "$STATE/probe.error" ] || cat "$STATE/probe.error" >&2
    rm -f "$STATE/probe.error"
    return 1
}

# Closes the site for real: the maintenance route is written, loaded with a validated reload, the old workers are gone, and a request proves the page is served.
# The file alone changes nothing until Nginx reloads, and a stopped container's address can be given to its replacement while Nginx still sends requests to it.
# While Nginx is not running (a first deploy) it will start on the file, so there is nothing to apply or prove yet.
bmh_apply_maintenance_route() {
    local running
    bmh_route_to_maintenance || return 1
    # Not knowing whether Nginx runs is a failure, never "not running".
    running=$(dc ps -q --status running nginx) || return 1
    [ -n "$running" ] || return 0
    reload_nginx && drain_nginx && maintenance_page_served
}

# Puts the routing file back as it was ($1, read before the site was closed) and loads it, so the persisted configuration and what Nginx runs agree again.
# Fails when there is no previous route to put back or Nginx could not load it: the caller must say what is then unknown.
bmh_restore_route() {
    local running
    [ -n "$1" ] || return 1
    printf '%s\n' "$1" > "$STATE/routing/web.conf.new" &&
        chmod 644 "$STATE/routing/web.conf.new" &&
        mv "$STATE/routing/web.conf.new" "$STATE/routing/web.conf" || return 1
    running=$(dc ps -q --status running nginx) || return 1
    [ -z "$running" ] || { reload_nginx && drain_nginx; }
}

# The one lock of the host: a deploy (and its rollback), the backup, a restore, certificate publication, retention and the weekly update all take it,
# so none of them runs while another changes the same state. It is a file in a root-owned sticky folder (created by systemd-tmpfiles, mode 0660, group
# docker), so no one can replace or truncate it, and it is opened read-only: flock needs no write access.
# acquire_host_lock WAIT_SECONDS: 0 fails at once when it is held. A caller that already holds the lock (BMH_LOCK_HELD=1, set below and inherited
# by every child) does nothing, so a deploy that starts a backup never waits for itself. The kernel releases the lock when the script ends, even killed.
acquire_host_lock() {
    local wait=$1 lock=${BMH_LOCK_FILE:-/run/lock/bmh-forms-app.lock} status=0
    # A caller that holds the lock passes its descriptor 9 on. The claim is believed only when descriptor 9 is this lock file AND locking it again, without
    # waiting, succeeds: that is true for the very lock the caller holds (the descriptor is the same open file), and false when someone else holds it.
    if [ "${BMH_LOCK_HELD:-}" = 1 ] && [ "$(readlink /proc/self/fd/9 2> /dev/null)" = "$(readlink -f "$lock")" ] && flock -n 9; then return 0; fi
    [ -r "$lock" ] || die "Cannot open the host lock $lock: the server is not configured. Run the Configure step first."
    exec 9< "$lock"
    if [ "$wait" -eq 0 ]; then
        flock -n 9 || status=$?
    else
        echo "Waiting up to $((wait / 60)) minutes for the host lock (a deploy, backup, restore or update holds it)." >&2
        flock -w "$wait" 9 || status=$?
    fi
    case $status in
        0) export BMH_LOCK_HELD=1 ;;
        1) die 'Another deploy, backup, restore or server update holds the host lock: wait for it to finish and run this again.' ;;
        *) die "Could not take the host lock (flock exit status $status). Is flock installed?" ;;
    esac
}
