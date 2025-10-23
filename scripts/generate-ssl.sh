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
    # Generate Let's Encrypt certificate for production
    log "Setting up Let's Encrypt certificate for $DOMAIN..."
    
    # Create certbot directory
    mkdir -p ./nginx/certbot
    
    # Check if certbot is available
    if ! command -v certbot &> /dev/null; then
        warning "Certbot not found. Installing..."
        
        # Install certbot (Ubuntu/Debian)
        if command -v apt-get &> /dev/null; then
            sudo apt-get update
            sudo apt-get install -y certbot
        # Install certbot (CentOS/RHEL)
        elif command -v yum &> /dev/null; then
            sudo yum install -y certbot
        else
            error "Cannot install certbot automatically. Please install certbot manually."
        fi
    fi
    
    # Stop nginx if running
    if docker-compose ps nginx | grep -q "Up"; then
        log "Stopping nginx for certificate generation..."
        docker-compose stop nginx
    fi
    
    # Generate certificate
    log "Generating Let's Encrypt certificate..."
    sudo certbot certonly \
        --standalone \
        --email admin@$DOMAIN \
        --agree-tos \
        --no-eff-email \
        --domains $DOMAIN \
        --cert-path $SSL_DIR/cert.pem \
        --key-path $SSL_DIR/key.pem \
        --fullchain-path $SSL_DIR/fullchain.pem
    
    # Copy certificates to nginx directory
    sudo cp /etc/letsencrypt/live/$DOMAIN/fullchain.pem $SSL_DIR/cert.pem
    sudo cp /etc/letsencrypt/live/$DOMAIN/privkey.pem $SSL_DIR/key.pem
    sudo chown $(whoami):$(whoami) $SSL_DIR/*.pem
    
    success "Let's Encrypt certificate generated for $DOMAIN"
    
    # Create renewal script
    cat > ./scripts/renew-ssl.sh << EOF
#!/bin/bash
# SSL Certificate Renewal Script

set -e

log() {
    echo -e "\033[0;34m[INFO]\033[0m \$1"
}

success() {
    echo -e "\033[0;32m✅ \$1\033[0m"
}

log "Renewing SSL certificate for $DOMAIN..."

# Stop nginx
docker-compose stop nginx

# Renew certificate
sudo certbot renew --standalone

# Copy renewed certificates
sudo cp /etc/letsencrypt/live/$DOMAIN/fullchain.pem $SSL_DIR/cert.pem
sudo cp /etc/letsencrypt/live/$DOMAIN/privkey.pem $SSL_DIR/key.pem
sudo chown \$(whoami):\$(whoami) $SSL_DIR/*.pem

# Restart nginx
docker-compose start nginx

success "SSL certificate renewed successfully"
EOF
    
    chmod +x ./scripts/renew-ssl.sh
    
    log "Created renewal script: ./scripts/renew-ssl.sh"
    warning "Set up cron job to run renewal script monthly:"
    echo "0 3 1 * * /path/to/BMH-Forms-App/scripts/renew-ssl.sh"
fi

# Set proper permissions
chmod 600 $SSL_DIR/*.pem 2>/dev/null || true

success "SSL setup completed for $MODE mode"
log "Certificate location: $SSL_DIR/"
log "Next steps:"
echo "1. Start nginx: docker-compose up -d nginx"
echo "2. Test SSL: curl -k https://$DOMAIN/health"
if [ "$MODE" = "production" ]; then
    echo "3. Set up certificate renewal cron job"
fi
