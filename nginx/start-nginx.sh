#!/bin/sh

# Nginx startup script with SSL certificate handling

set -e

log() {
    echo "[$(date +'%Y-%m-%d %H:%M:%S')] $1"
}

# Check if we're in development or production mode
if [ "$SSL_MODE" = "production" ]; then
    if [ -z "${DOMAIN:-}" ]; then
        log "ERROR: DOMAIN is required when SSL_MODE=production. Load secrets before starting Docker Compose."
        exit 1
    fi
    log "Production mode: Setting up SSL for $DOMAIN"
    
    # Validate the exact paths used by prod/nginx.conf and the reload watcher.
    # Deployment creates these as symlinks to live/$DOMAIN for Let's Encrypt;
    # keep those symlinks intact so renewals are picked up automatically.
    CERT_FLAT="/etc/nginx/ssl/cert.pem"
    KEY_FLAT="/etc/nginx/ssl/key.pem"
    
    if [ -f "$CERT_FLAT" ] && [ -f "$KEY_FLAT" ]; then
        log "SSL certificates found at /etc/nginx/ssl (flat layout)"
    else
        log "SSL certificate paths missing or broken: $CERT_FLAT and $KEY_FLAT"
        log "For existing Let's Encrypt certificates, run the deployment script on the host to create cert.pem/key.pem symlinks."
        log "Run the HTTPS configuration in infra/ansible/deploy.yml on this host."
        log "Or place cert.pem and key.pem in nginx/ssl/ then restart nginx."
        exit 1
    fi

    # Config is baked in by prod/Dockerfile as /etc/nginx/nginx.conf — do not swap at runtime.
    if [ ! -f /etc/nginx/nginx.conf ]; then
        log "ERROR: /etc/nginx/nginx.conf missing (image build misconfigured)"
        exit 1
    fi
    log "Using image nginx config (/etc/nginx/nginx.conf)"
    
else
    log "Development mode: Using self-signed certificates or HTTP only"
    
    # Generate self-signed certificate if not exists
    if [ ! -f "/etc/nginx/ssl/cert.pem" ] || [ ! -f "/etc/nginx/ssl/key.pem" ]; then
        log "Generating self-signed certificate for development..."
        
        openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
            -keyout /etc/nginx/ssl/key.pem \
            -out /etc/nginx/ssl/cert.pem \
            -subj "/C=BR/ST=SP/L=SaoPaulo/O=BMH/OU=IT/CN=localhost" \
            -addext "subjectAltName=DNS:localhost,DNS:127.0.0.1,IP:127.0.0.1"
        
        log "Self-signed certificate generated"
    fi
fi

# Substitute environment variables in nginx config (if DOMAIN is set)
if [ -n "$DOMAIN" ]; then
    log "Substituting DOMAIN variable ($DOMAIN) in nginx config..."
    BMH_UPSTREAM_FILE=/etc/nginx/default-upstream.conf
    if [ -f /etc/nginx/routing/web.conf ]; then
        BMH_UPSTREAM_FILE=/etc/nginx/routing/web.conf
    fi
    export BMH_UPSTREAM_FILE
    envsubst '${DOMAIN} ${BMH_UPSTREAM_FILE}' < /etc/nginx/nginx.conf > /tmp/nginx.conf
    mv /tmp/nginx.conf /etc/nginx/nginx.conf
fi

# Test nginx configuration
log "Testing nginx configuration..."
nginx -t

cert_watch_loop() {
    CERT_PATH="/etc/nginx/ssl/cert.pem"
    KEY_PATH="/etc/nginx/ssl/key.pem"

    last_enddate=""
    while true; do
        if [ -f "$CERT_PATH" ] && [ -f "$KEY_PATH" ]; then
            # Compare certificate end date rather than file metadata.
            # This works reliably even when cert.pem/key.pem are symlinks to live/*.
            enddate="$(openssl x509 -in "$CERT_PATH" -noout -enddate 2>/dev/null || true)"
            if [ -n "$last_enddate" ] && [ -n "$enddate" ] && [ "$enddate" != "$last_enddate" ]; then
                log "Certificate changed ($enddate); reloading nginx..."
                nginx -s reload || true
            fi
            if [ -n "$enddate" ]; then
                last_enddate="$enddate"
            fi
        fi
        sleep 60
    done
}

# In production, certbot may renew certificates in the mounted volume.
# Watch for changes and reload nginx without requiring Docker socket access.
if [ "$SSL_MODE" = "production" ] && [ -n "$DOMAIN" ]; then
    cert_watch_loop &
fi

# Start nginx
log "Starting nginx..."
exec nginx -g "daemon off;"
