#!/bin/sh

# Development only (nginx/dev/Dockerfile): makes a self-signed certificate when there is none, puts DOMAIN into the configuration and starts Nginx.
# The production image has no start-up script: it uses the official image's own, a certificate bundle published by scripts/renew-certificate.sh and a
# configuration rendered from nginx/prod/templates (see nginx/prod/Dockerfile).

set -e

log() {
    echo "[$(date +'%Y-%m-%d %H:%M:%S')] $1"
}

CERT=/etc/nginx/ssl/cert.pem
KEY=/etc/nginx/ssl/key.pem

# Keep a usable certificate: the developer may have trusted it, and a new one would need trusting again.
certificate_problem() {
    [ -s "$CERT" ] && [ -s "$KEY" ] || { echo "missing"; return; }
    openssl x509 -in "$CERT" -noout 2>/dev/null || { echo "unreadable"; return; }
    [ "$(openssl x509 -in "$CERT" -noout -pubkey | openssl sha256)" = "$(openssl pkey -in "$KEY" -pubout 2>/dev/null | openssl sha256)" ] \
        || { echo "not matching its key"; return; }
    openssl x509 -in "$CERT" -noout -checkend 0 >/dev/null || { echo "expired"; return; }
}

problem=$(certificate_problem)
if [ -n "$problem" ]; then
    log "Certificate $problem: generating a self-signed development certificate for localhost..."
    # Written next to the final files and moved into place together, so a failed run leaves no half-written pair.
    # 825 days is the longest validity macOS and iOS accept for a locally trusted server certificate.
    openssl req -x509 -quiet -nodes -newkey rsa:2048 -sha256 -days 825 \
        -keyout "$KEY.new" -out "$CERT.new" \
        -subj "/CN=localhost" \
        -addext "subjectAltName=DNS:localhost,IP:127.0.0.1,IP:::1" \
        -addext "basicConstraints=critical,CA:FALSE" \
        -addext "keyUsage=critical,digitalSignature,keyEncipherment" \
        -addext "extendedKeyUsage=serverAuth"
    chmod 600 "$KEY.new"
    mv "$KEY.new" "$KEY"
    mv "$CERT.new" "$CERT"
    log "Trust it once on this computer (see README, Local HTTPS)."
elif ! openssl x509 -in "$CERT" -noout -checkend 2592000 >/dev/null; then
    log "WARNING: the development certificate expires within 30 days. Delete nginx/ssl/*.pem and restart nginx to renew it."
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
