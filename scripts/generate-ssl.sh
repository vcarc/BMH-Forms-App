#!/bin/bash

# SSL Certificate Generation Script for BMH Forms App
# Supports both development (self-signed) and production (Let's Encrypt)

set -e

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Functions
log() {
    echo -e "${BLUE}[INFO]${NC} $1"
}

success() {
    echo -e "${GREEN}✅ $1${NC}"
}

warning() {
    echo -e "${YELLOW}⚠️  $1${NC}"
}

error() {
    echo -e "${RED}❌ $1${NC}"
    exit 1
}

# Resolve host paths consistently, including when invoked outside the repository.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$PROJECT_ROOT"
source "$SCRIPT_DIR/lib/compose.sh"

# Check if running in development or production
if [ "${1:-}" = "dev" ]; then
    MODE="development"
    DOMAIN="localhost"
    SSL_DIR="./nginx/ssl"
    log "Generating self-signed SSL certificate for development..."
else
    MODE="production"
    DOMAIN=${1:-""}
    export DOMAIN
    SSL_DIR="./nginx/ssl"
    
    if [ -z "$DOMAIN" ]; then
        error "Please provide domain name for production SSL: ./scripts/generate-ssl.sh yourdomain.com"
    fi
    
    log "Generating Let's Encrypt SSL certificate for $DOMAIN..."
fi

# Create SSL directory
mkdir -p "$SSL_DIR"

if [ "$MODE" = "development" ]; then
    # Dev and production use the same relative directory in separate checkouts.
    # Never follow production symlinks and overwrite a managed certificate/key.
    if [ -L "$SSL_DIR/cert.pem" ] || [ -L "$SSL_DIR/key.pem" ] || \
        [ -d "$SSL_DIR/live" ] || [ -d "$SSL_DIR/renewal" ]; then
        error "Production certificate state found; use a separate development checkout"
    fi
    # Generate self-signed certificate for development
    log "Creating self-signed certificate for localhost..."
    
    openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
        -keyout "$SSL_DIR/key.pem" \
        -out "$SSL_DIR/cert.pem" \
        -subj "/C=BR/ST=SP/L=SaoPaulo/O=BMH/OU=IT/CN=localhost" \
        -addext "subjectAltName=DNS:localhost,DNS:127.0.0.1,IP:127.0.0.1"
    
    success "Self-signed certificate generated for development"
    warning "Browser will show security warning - this is normal for development"
    
elif [ "$MODE" = "production" ]; then
    # Production uses the dockerized certbot service + webroot challenge.
    # This ensures the full /etc/letsencrypt state (renewal configs, accounts, etc.)
    # lives under ./nginx/ssl so the certbot container can auto-renew.
    log "Setting up Let's Encrypt certificate via dockerized certbot (webroot)..."

    # Ensure required dirs exist
    mkdir -p ./nginx/certbot/.well-known/acme-challenge

    certificate_state=$(prepare_production_certificate "$DOMAIN")
    if [ "$certificate_state" = missing ]; then
        # TLS-configured nginx needs a certificate before it can serve HTTP-01.
        # This short-lived bootstrap pair is replaced only after certbot succeeds.
        warning "Creating a temporary certificate to serve the initial ACME challenge"
        openssl req -x509 -nodes -days 1 -newkey rsa:2048 \
            -keyout "$SSL_DIR/key.pem" -out "$SSL_DIR/cert.pem" \
            -subj "/CN=$DOMAIN" -addext "subjectAltName=DNS:$DOMAIN"
    fi

    # Ensure nginx is running so HTTP-01 challenges can be served
    if ! compose -f docker-compose.prod.yml ps nginx 2>/dev/null | grep -q "Up"; then
        log "Starting nginx (required for webroot challenge)..."
        if [ -f "$PROJECT_ROOT/.deploy/current-image" ]; then
            # deploy.sh owns the web containers and their image; starting
            # dependencies here could replace them with a default image.
            compose -f docker-compose.prod.yml up -d --no-deps phpmyadmin nginx
        else
            compose -f docker-compose.prod.yml up -d phpmyadmin nginx
        fi
    fi

    log "Requesting/renewing certificate for $DOMAIN..."
    # Override the /bin/sh -c entrypoint set in docker-compose.prod.yml so that
    # certbot certonly arguments are passed directly to the certbot binary.
    compose -f docker-compose.prod.yml run --rm \
        --entrypoint certbot certbot \
        certonly \
        --webroot \
        --webroot-path=/var/www/certbot \
        --domains "$DOMAIN" \
        --email "admin@$DOMAIN" \
        --agree-tos \
        --no-eff-email \
        --keep-until-expiring

    # Validate and link the issued pair without traversing root-owned host paths.
    prepare_production_certificate "$DOMAIN" managed >/dev/null

    success "Let's Encrypt certificate ready for $DOMAIN"

    log "Reloading nginx..."
    compose -f docker-compose.prod.yml exec -T nginx nginx -t
    compose -f docker-compose.prod.yml exec -T nginx nginx -s reload
fi

# Keep the certificate world-readable and the private key owner-only.
# Do not chmod *.pem: cert.pem/key.pem are often symlinks into live/.
if [ "$MODE" = development ]; then
    chmod 644 "$SSL_DIR/cert.pem"
    chmod 600 "$SSL_DIR/key.pem"
fi

success "SSL setup completed for $MODE mode"
log "Certificate location: $SSL_DIR/"
log "Next steps:"
if [ "$MODE" = "production" ]; then
    echo "Test HTTPS: curl --fail https://$DOMAIN/login"
    echo "Auto-renew is handled by the certbot container in docker-compose.prod.yml"
else
    echo "Start local services using docs/DEV_SETUP.md"
    echo "Test local HTTPS: curl --insecure --fail https://localhost/login"
fi
