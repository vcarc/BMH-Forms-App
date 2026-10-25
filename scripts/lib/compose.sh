#!/usr/bin/env bash
# Prefer the Compose plugin; retain compatibility with existing legacy hosts.
# Sourcing this file performs no Docker operation.
compose() {
    # Managed hosts opt in to journal collection without changing local Docker.
    local root file value previous= args=()
    root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd) || return 1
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

# Certbot owns live/ and archive/ as root. Inspect them in its container rather
# than weakening permissions so the host deployment user can traverse them.
prepare_production_certificate() {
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
