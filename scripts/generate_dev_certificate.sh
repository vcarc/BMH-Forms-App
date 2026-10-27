#!/usr/bin/env bash
# Local HTTPS only. Production certificates are managed by Ansible.
set -euo pipefail
[ "${1:-}" = dev ] && [ "$#" = 1 ] || { echo 'Usage: scripts/generate_dev_certificate.sh dev' >&2; exit 2; }
cd "$(dirname "${BASH_SOURCE[0]}")/.."
SSL_DIR=./nginx/ssl
mkdir -p "$SSL_DIR"
if [ -L "$SSL_DIR/cert.pem" ] || [ -L "$SSL_DIR/key.pem" ] || [ -d "$SSL_DIR/live" ] || [ -d "$SSL_DIR/renewal" ]; then
    echo 'Production certificate state found; use a separate development checkout.' >&2
    exit 1
fi
openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
    -keyout "$SSL_DIR/key.pem" -out "$SSL_DIR/cert.pem" \
    -subj /CN=localhost -addext 'subjectAltName=DNS:localhost,IP:127.0.0.1'
chmod 644 "$SSL_DIR/cert.pem"
chmod 600 "$SSL_DIR/key.pem"
