#!/bin/sh

# Development only (nginx/dev/Dockerfile): makes a self-signed certificate when there is none, puts DOMAIN into the configuration and starts Nginx.
# The production image has no start-up script: it uses the official image's own, a certificate bundle published by scripts/renew-certificate.sh and a
# configuration rendered from nginx/prod/templates (see nginx/prod/Dockerfile).

set -e

log() {
    echo "[$(date +'%Y-%m-%d %H:%M:%S')] $1"
}

if [ ! -f /etc/nginx/ssl/cert.pem ] || [ ! -f /etc/nginx/ssl/key.pem ]; then
    log "Generating a self-signed certificate for development..."
    openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
        -keyout /etc/nginx/ssl/key.pem \
        -out /etc/nginx/ssl/cert.pem \
        -subj "/C=BR/ST=SP/L=SaoPaulo/O=BMH/OU=IT/CN=localhost" \
        -addext "subjectAltName=DNS:localhost,DNS:127.0.0.1,IP:127.0.0.1" \
        -addext "extendedKeyUsage=serverAuth"
fi

if [ -n "$DOMAIN" ]; then
    # envsubst needs the variable names as literal text, so the single quotes are intended.
    # shellcheck disable=SC2016
    envsubst '${DOMAIN}' < /etc/nginx/nginx.conf > /tmp/nginx.conf
    mv /tmp/nginx.conf /etc/nginx/nginx.conf
fi

nginx -t
log "Starting nginx..."
exec nginx -g "daemon off;"
