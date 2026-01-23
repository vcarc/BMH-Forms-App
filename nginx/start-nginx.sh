#!/bin/sh

# Nginx startup script with SSL certificate handling

set -e

log() {
    echo "[$(date +'%Y-%m-%d %H:%M:%S')] $1"
}

# Check if we're in development or production mode
if [ "$SSL_MODE" = "production" ] && [ -n "$DOMAIN" ]; then
    log "Production mode: Setting up SSL for $DOMAIN"
    
    # Check if certificates exist
    if [ ! -f "/etc/nginx/ssl/cert.pem" ] || [ ! -f "/etc/nginx/ssl/key.pem" ]; then
        log "SSL certificates not found. Generating Let's Encrypt certificate..."
        
        # Stop nginx temporarily for certificate generation
        nginx -s quit 2>/dev/null || true
        
        # Generate certificate
        certbot certonly \
            --standalone \
            --email admin@$DOMAIN \
            --agree-tos \
            --no-eff-email \
            --domains $DOMAIN \
            --non-interactive
        
        # Copy certificates
        cp /etc/letsencrypt/live/$DOMAIN/fullchain.pem /etc/nginx/ssl/cert.pem
        cp /etc/letsencrypt/live/$DOMAIN/privkey.pem /etc/nginx/ssl/key.pem
        
        log "SSL certificate generated successfully"
    else
        log "SSL certificates found, using existing certificates"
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

# Start nginx
log "Starting nginx..."
exec nginx -g "daemon off;"
