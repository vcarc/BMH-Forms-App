#!/bin/sh

# Nginx startup script with SSL certificate handling

set -e

log() {
    echo "[$(date +'%Y-%m-%d %H:%M:%S')] $1"
}

# Check if we're in development or production mode
if [ "$SSL_MODE" = "production" ] && [ -n "$DOMAIN" ]; then
    log "Production mode: Setting up SSL for $DOMAIN"
    
    # Check for certificates (flat layout from generate-ssl.sh or LE layout)
    CERT_FLAT="/etc/nginx/ssl/cert.pem"
    KEY_FLAT="/etc/nginx/ssl/key.pem"
    CERT_LE="/etc/letsencrypt/live/$DOMAIN/fullchain.pem"
    KEY_LE="/etc/letsencrypt/live/$DOMAIN/privkey.pem"
    
    if [ -f "$CERT_FLAT" ] && [ -f "$KEY_FLAT" ]; then
        log "SSL certificates found at /etc/nginx/ssl (flat layout)"
    elif [ -f "$CERT_LE" ] && [ -f "$KEY_LE" ]; then
        log "SSL certificates found at /etc/letsencrypt/live/$DOMAIN"
    else
        log "SSL certificates not found. /etc/letsencrypt is read-only; certbot cannot run here."
        log "On the HOST run: ./scripts/generate-ssl.sh $DOMAIN"
        log "Or place cert.pem and key.pem in nginx/ssl/ then restart nginx."
        exit 1
    fi
    
    # Use production nginx config
    cp /etc/nginx/nginx-prod.conf /etc/nginx/nginx.conf 2>/dev/null || {
        log "Production config not found, using development config"
    }
    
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
    envsubst '${DOMAIN}' < /etc/nginx/nginx.conf > /tmp/nginx.conf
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
