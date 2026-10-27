#!/usr/bin/env bash
# Prefer the Compose plugin; retain compatibility with existing legacy hosts.
# Sourcing this file performs no Docker operation.
compose() {
    # Managed hosts opt in to journal collection without changing local Docker.
    local root file value previous= args=()
    root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd) || return 1
    if [ -f "$root/versions.env" ]; then
        set -a
        source "$root/versions.env"
        set +a
    fi
    file="$root/.deploy/compose.logging.yml"
    for value in "$@"; do
        args+=("$value")
        if [ "$previous" = -f ] && [ "${value##*/}" = docker-compose.prod.yml ] && { [ -e "$file" ] || [ -L "$file" ]; }; then
            if [ -L "$root/.deploy" ] || [ -L "$file" ] || [ ! -f "$file" ] || [ ! -O "$file" ]; then
                echo 'Managed logging configuration must be a regular file owned by the deployment user.' >&2
                return 1
            fi
            args+=(-f "$file")
        fi
        previous=$value
    done
    if docker compose version >/dev/null 2>&1; then
        docker compose "${args[@]}"
    elif command -v docker-compose >/dev/null 2>&1; then
        docker-compose "${args[@]}"
    else
        echo "Docker Compose is required (docker compose or docker-compose)." >&2
        return 127
    fi
}
