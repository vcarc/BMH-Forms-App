#!/usr/bin/env bash
# Shared deployment functions. Callers set PROJECT_ROOT and change into the checkout first.
source "${PROJECT_ROOT}/scripts/lib/compose.sh"
source "${PROJECT_ROOT}/scripts/lib/environment.sh"
configure_host_environment "$PROJECT_ROOT" || return $?

load_secrets() {
    if [ -z "${BMH_NGINX_IMAGE:-}" ] && [ -f "$PROJECT_ROOT/.deploy/current-nginx-image" ]; then
        read -r BMH_NGINX_IMAGE < "$PROJECT_ROOT/.deploy/current-nginx-image"
        [[ "$BMH_NGINX_IMAGE" =~ ^[a-z0-9./_-]+@sha256:[0-9a-f]{64}$ ]] || return 1
        export BMH_NGINX_IMAGE
    fi
    if [ "$BMH_ENVIRONMENT" = prod ] && [ -f "${PROJECT_ROOT}/load_secrets.sh" ]; then
        # Preserve existing Lightsail-specific loading and credential behavior.
        echo 'Using untracked ./load_secrets.sh instead of scripts/load_secrets.sh.' >&2
        source "${PROJECT_ROOT}/load_secrets.sh"
    else
        source "${PROJECT_ROOT}/scripts/load_secrets.sh"
    fi
}

# One-off commands (admin creation, standalone migrations) use the deployed image.
select_active_release() {
    local record="${PROJECT_ROOT}/.deploy/current-image" image extra
    [ -f "$record" ] || return 0
    if ! read -r image extra < "$record" || [ -z "$image" ] || [ -n "$extra" ]; then
        echo 'Invalid .deploy/current-image; refusing to select an application image.' >&2
        return 1
    fi
    export BMH_APP_IMAGE=$image
}

# The release embedded in the image is also the namespace of its static assets.
image_release() {
    local version
    version=$(docker image inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$1" | sed -n 's/^STATIC_FILE_VERSION=//p') || return 1
    if ! [[ "$version" =~ ^[a-z0-9][a-z0-9_.-]*$ ]] || [ "$version" = dev ]; then
        echo "Image $1 has no release ID; build with --build-arg BMH_VERSION=<commit>." >&2
        return 1
    fi
    printf '%s\n' "$version"
}

# Snapshot assets before routing traffic. A private staging directory prevents
# nginx from seeing a partially copied release; existing releases stay immutable.
cache_release_assets() (
    set -euo pipefail
    local container=$1 version=$2 assets="$PROJECT_ROOT/.deploy/assets" staging=
    [[ "$version" =~ ^[a-z0-9][a-z0-9_.-]*$ ]] || exit 1
    [ ! -L "$assets" ] && [ ! -L "$assets/$version" ] || exit 1
    mkdir -p "$assets"
    chmod 755 "$assets"
    [ ! -d "$assets/$version" ] || exit 0
    staging=$(mktemp -d "$assets/.extract.XXXXXX")
    trap 'rm -rf -- "$staging"' EXIT
    docker cp "$container:/app/app/static/." "$staging/"
    chmod -R a+rX "$staging"
    mv "$staging" "$assets/$version"
)

prune_release_assets() {
    local current=$1 previous=${2:-} directory version
    for directory in "$PROJECT_ROOT/.deploy/assets"/*; do
        [ -d "$directory" ] && [ ! -L "$directory" ] || continue
        version=${directory##*/}
        [[ "$version" =~ ^[a-z0-9][a-z0-9_.-]*$ ]] || continue
        [ "$version" = "$current" ] || [ "$version" = "$previous" ] || rm -rf -- "$directory"
    done
}

# Require enough memory for the old and new application containers to overlap.
assert_release_memory() {
    local memory_file=${1:-/proc/meminfo} available minimum=${BMH_MIN_AVAILABLE_MB:-768}
    [[ "$minimum" =~ ^[1-9][0-9]*$ ]] || { echo 'Invalid BMH_MIN_AVAILABLE_MB.' >&2; return 2; }
    if [ ! -r "$memory_file" ]; then
        if [ "$#" -gt 0 ] || [ "$(uname -s)" = Linux ]; then
            echo 'Cannot read host memory information; deployment stopped.' >&2
            return 1
        fi
        echo 'Deployment memory check is unavailable on this operating system.' >&2
        return 0
    fi
    available=$(awk '/^MemAvailable:/ {print $2; found=1} END {if (!found) exit 1}' "$memory_file") || {
        echo 'Cannot determine available host memory; deployment stopped.' >&2; return 1;
    }
    if [[ ! "$available" =~ ^(0|[1-9][0-9]*)$ ]]; then
        echo 'Invalid available-memory value; deployment stopped.' >&2
        return 1
    fi
    if [ "$available" -lt "$((minimum * 1024))" ]; then
        echo "Insufficient available memory: $((available / 1024)) MiB; need ${minimum} MiB. Current release stays selected. Free memory, deploy with --maintenance, or set BMH_MIN_AVAILABLE_MB after testing." >&2
        return 1
    fi
}

# Sample MemAvailable (MiB) once a second while the old and new web containers overlap, then report the lowest value.
# Measurement only: it never fails the deployment.
start_memory_watch() {
    local memory_file=${1:-/proc/meminfo}
    [ -r "$memory_file" ] || return 0
    memory_samples=$(mktemp) || return 0
    # Ends by itself if the deployment is killed without running its exit trap, and holds no inherited output open.
    ( parent=$$; while kill -0 "$parent" 2>/dev/null; do
        awk '/^MemAvailable:/ {print int($2 / 1024)}' "$memory_file"; sleep 1
    done >> "$memory_samples" ) 2>/dev/null </dev/null &
    memory_watch_pid=$!
}

stop_memory_watch() {
    local lowest
    [ -n "${memory_watch_pid:-}" ] || return 0
    kill "$memory_watch_pid" 2>/dev/null || true
    wait "$memory_watch_pid" 2>/dev/null || true
    memory_watch_pid=
    lowest=$(sort -n "$memory_samples" 2>/dev/null | sed -n 1p) || lowest=
    rm -f "$memory_samples"
    if [ -n "$lowest" ]; then
        echo "Lowest available memory while both web containers ran: ${lowest} MiB (required to start: ${BMH_MIN_AVAILABLE_MB:-768} MiB)."
    fi
}

assert_release_disk() {
    local directory=$1 minimum=${BMH_MIN_FREE_MB:-6144} available listing
    [[ "$minimum" =~ ^[1-9][0-9]*$ ]] || { echo 'Invalid BMH_MIN_FREE_MB.' >&2; return 2; }
    listing=$(df -Pm "$directory") || {
        echo 'Cannot determine free disk space; deployment stopped.' >&2; return 1;
    }
    available=$(printf '%s\n' "$listing" | awk 'NR==2 {print $4}')
    [[ "$available" =~ ^(0|[1-9][0-9]*)$ ]] || {
        echo 'Invalid free-disk value; deployment stopped.' >&2; return 1;
    }
    [ "$available" -ge "$minimum" ] || { echo 'Insufficient free disk space to pull and deploy the candidate image.' >&2; return 1; }
}

# Never discard an uncertainty marker left by the database backup command.
release_deployment_lock() {
    local state=$1
    if [ -e "$state/lock/retain" ]; then
        echo 'WARNING: deployment lock retained; inspect container dump cleanup before retrying.' >&2
        return 0
    fi
    rm -f "$state/lock/pid"
    rmdir "$state/lock"
}

# Certbot owns live/ and archive/ as root. Inspect them in its container rather
# than weakening permissions so the host deployment user can traverse them.
prepare_certificate_files() {
    local domain=$1 requirement=${2:-existing}
    if ! [[ "$domain" =~ ^[a-zA-Z0-9][a-zA-Z0-9.-]*[a-zA-Z0-9]$ ]] || [[ "$domain" == *..* ]]; then
        echo 'Invalid certificate domain.' >&2
        return 1
    fi
    compose -f docker-compose.prod.yml run --rm --no-deps -T --user 0 \
        --entrypoint sh certbot -ec '
        cd "$1"
        domain=$2
        if [ -d cert.pem ] || [ -d key.pem ]; then
            echo "Certificate paths must be files, not directories." >&2
            exit 1
        fi
        if [ -s "live/$domain/fullchain.pem" ] && [ -s "live/$domain/privkey.pem" ]; then
            ln -sf "live/$domain/fullchain.pem" cert.pem
            ln -sf "live/$domain/privkey.pem" key.pem
            chmod 644 cert.pem
            chmod 600 key.pem
            printf "managed\n"
        elif [ "$3" = managed ]; then
            echo "Certbot returned without the expected certificate files." >&2
            exit 1
        elif [ -e "live/$domain" ] || [ -L cert.pem ] || [ -L key.pem ]; then
            echo "Incomplete managed certificate; refusing to replace it." >&2
            exit 1
        elif [ -s cert.pem ] && [ -s key.pem ]; then
            chmod 644 cert.pem
            chmod 600 key.pem
            printf "flat\n"
        elif [ -e cert.pem ] || [ -e key.pem ]; then
            echo "Incomplete certificate pair; refusing to replace it." >&2
            exit 1
        else
            printf "missing\n"
        fi
        ' bmh-certificates /etc/letsencrypt "$domain" "$requirement"
}

# Supply a short-lived certificate only when Nginx has no certificate to start with.
# ACME issuance remains in Ansible; existing certificate files are never replaced here.
prepare_bootstrap_certificate() {
    local domain=$1 state directory="$PROJECT_ROOT/nginx/ssl"
    mkdir -p "$directory" || return $?
    state=$(prepare_certificate_files "$domain") || return $?
    if [ "$state" != missing ]; then
        printf '%s\n' "$state"
        return 0
    fi
    (umask 077; openssl req -x509 -nodes -days 1 -newkey rsa:2048 \
        -keyout "$directory/key.pem" -out "$directory/cert.pem" \
        -subj "/CN=$domain" -addext "subjectAltName=DNS:$domain" >/dev/null 2>&1) || return $?
    chmod 644 "$directory/cert.pem" || return $?
    chmod 600 "$directory/key.pem" || return $?
    printf 'temporary\n'
}
