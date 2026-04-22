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

# Determine compose command (docker compose vs docker-compose)
compose() {
    if command -v docker-compose >/dev/null 2>&1; then
        docker-compose "$@"
    else
        docker compose "$@"
    fi
}

# Check if running in development or production
if [ "$1" = "dev" ]; then
    MODE="development"
    DOMAIN="localhost"
    SSL_DIR="./nginx/ssl"
    log "Generating self-signed SSL certificate for development..."
else
    MODE="production"
    DOMAIN=${1:-""}
    SSL_DIR="./nginx/ssl"
    
    if [ -z "$DOMAIN" ]; then
        error "Please provide domain name for production SSL: ./scripts/generate-ssl.sh yourdomain.com"
    fi
    
    log "Generating Let's Encrypt SSL certificate for $DOMAIN..."
fi

# Create SSL directory
mkdir -p $SSL_DIR

if [ "$MODE" = "development" ]; then
    # Generate self-signed certificate for development
    log "Creating self-signed certificate for localhost..."
    
    openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
        -keyout $SSL_DIR/key.pem \
        -out $SSL_DIR/cert.pem \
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

    # Ensure nginx is running so HTTP-01 challenges can be served
    if ! compose -f docker-compose.prod.yml ps nginx 2>/dev/null | grep -q "Up"; then
        log "Starting nginx (required for webroot challenge)..."
        compose -f docker-compose.prod.yml up -d nginx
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

    # Nginx is configured to use flat /etc/nginx/ssl/cert.pem + key.pem.
    # In production we keep those as symlinks to the LE live cert so renewal updates are picked up.
    if [ -f "./nginx/ssl/live/$DOMAIN/fullchain.pem" ] && [ -f "./nginx/ssl/live/$DOMAIN/privkey.pem" ]; then
        ln -sf "live/$DOMAIN/fullchain.pem" "./nginx/ssl/cert.pem"
        ln -sf "live/$DOMAIN/privkey.pem" "./nginx/ssl/key.pem"
    fi

    # Permissions: nginx needs to read; keep private key restricted.
    chmod 755 ./nginx/ssl 2>/dev/null || true
    chmod 644 ./nginx/ssl/cert.pem 2>/dev/null || true
    chmod 600 ./nginx/ssl/key.pem 2>/dev/null || true

    success "Let's Encrypt certificate ready for $DOMAIN"

    log "Reloading nginx..."
    compose -f docker-compose.prod.yml restart nginx
fi

# Set proper permissions
chmod 600 $SSL_DIR/*.pem 2>/dev/null || true

success "SSL setup completed for $MODE mode"
log "Certificate location: $SSL_DIR/"
log "Next steps:"
echo "1. Start nginx: docker-compose -f docker-compose.prod.yml up -d nginx"
echo "2. Test SSL: curl -k https://$DOMAIN/health"
if [ "$MODE" = "production" ]; then
    echo "3. Auto-renew is handled by the certbot container in docker-compose.prod.yml"
fi
