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
    mkdir -p "$STATE/routing"
    printf 'server 127.0.0.1:5000;\n' > "$STATE/routing/web.conf.new"
    chmod 644 "$STATE/routing/web.conf.new"
    mv "$STATE/routing/web.conf.new" "$STATE/routing/web.conf"
}

dc() { docker compose --project-directory "$ROOT" --env-file "$RELEASE/versions.env" --env-file "$ROOT/.env" "$@"; }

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
