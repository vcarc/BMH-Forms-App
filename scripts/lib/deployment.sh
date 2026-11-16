#!/usr/bin/env bash
# Shared deployment functions. Callers set PROJECT_ROOT and change into the checkout first.
source "${PROJECT_ROOT}/scripts/lib/compose.sh"
source "${PROJECT_ROOT}/scripts/lib/environment.sh"
configure_host_environment "$PROJECT_ROOT" || return $?

load_secrets() {
    if [ "$BMH_ENVIRONMENT" = prod ] && [ -f "${PROJECT_ROOT}/load_secrets.sh" ]; then
        # Preserve existing Lightsail-specific loading and credential behavior.
        echo 'Using untracked ./load_secrets.sh instead of scripts/load_secrets.sh.' >&2
        source "${PROJECT_ROOT}/load_secrets.sh"
    else
        source "${PROJECT_ROOT}/scripts/load_secrets.sh"
    fi
}

# One-off commands (admin creation, certificate issuing) use the image the web container runs.
select_active_release() {
    local web image
    web=$(compose -f docker-compose.prod.yml ps -q web | head -n 1) || return 1
    [ -n "$web" ] || return 0
    image=$(docker inspect -f '{{.Config.Image}}' "$web") || return 1
    export BMH_APP_IMAGE=$image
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
