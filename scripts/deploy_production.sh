#!/bin/bash
set -e

echo "🚀 BMH Forms App - Production Deployment Script"
echo "=============================================="
echo
echo "This script handles full production deployment:"
echo "  • First-time setup (Parameter Store, SSL, directories)"
echo "  • Code updates (rebuilds containers, runs migrations)"
echo "  • For quick code-only updates, use: ./scripts/quick_update.sh"
echo

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# SSH disconnect resilience: suggest screen/tmux if not already inside one
if [ -z "${STY:-}" ] && [ -z "${TMUX:-}" ]; then
    echo -e "${YELLOW}💡 Tip: Deployment can take several minutes. To avoid SSH disconnect, run in screen or tmux:${NC}"
    echo "   screen -S deploy    # then: cd /opt/bmh-forms-app && source load_secrets.sh && ./scripts/deploy_production.sh"
    echo "   # If disconnected: ssh back in and run:  screen -r deploy"
    echo
fi

# Check if we're in the right directory
if [ ! -f "docker-compose.prod.yml" ]; then
    echo -e "${RED}❌ Error: docker-compose.prod.yml not found${NC}"
    echo "Please run this script from the project root directory"
    exit 1
fi

# Check Docker prerequisites
echo "🔍 Checking Docker prerequisites..."
if ! command -v docker &> /dev/null; then
    echo -e "${RED}❌ Docker is not installed${NC}"
    echo "Please install Docker first: https://docs.docker.com/get-docker/"
    exit 1
fi

if ! command -v docker-compose &> /dev/null; then
    echo -e "${RED}❌ Docker Compose is not installed${NC}"
    echo "Please install Docker Compose first: https://docs.docker.com/compose/install/"
    exit 1
fi

# Verify Docker is running
if ! docker info > /dev/null 2>&1; then
    echo -e "${RED}❌ Docker daemon is not running${NC}"
    echo "Please start Docker and try again"
    exit 1
fi

echo -e "${GREEN}✅ Docker prerequisites met${NC}"
echo

# Check AWS CLI
echo "🔍 Checking AWS CLI configuration..."
if ! aws sts get-caller-identity > /dev/null 2>&1; then
    echo -e "${RED}❌ AWS CLI not configured or no valid credentials${NC}"
    echo "Please run: aws configure"
    exit 1
fi
echo -e "${GREEN}✅ AWS CLI configured${NC}"
echo

# Check if Parameter Store is set up (only prompt on first deployment)
echo "🔍 Checking Parameter Store setup..."
if ! python3 scripts/test_parameter_store.py > /dev/null 2>&1; then
    echo -e "${YELLOW}⚠️  Parameter Store not set up yet${NC}"
    echo
    echo "This appears to be a first-time deployment."
    echo "You need to set up secrets in AWS Parameter Store first."
    echo "Choose an option:"
    echo "  1. Run interactive setup script (recommended)"
    echo "  2. Set up manually with AWS CLI"
    echo "  3. Exit and set up later"
    echo
    read -p "Enter choice (1-3): " choice
    
    case $choice in
        1)
            echo "Running Parameter Store setup..."
            python3 scripts/setup_parameter_store.py
            ;;
        2)
            echo "Manual setup instructions:"
            echo "1. Create parameters in AWS Console: https://console.aws.amazon.com/systems-manager/parameters"
            echo "2. Or use AWS CLI commands from PROD_DEPLOYMENT.md"
            echo "3. Run this script again when done"
            exit 0
            ;;
        3)
            echo "Exiting. Run this script again after setting up Parameter Store."
            exit 0
            ;;
        *)
            echo "Invalid choice. Exiting."
            exit 1
            ;;
    esac
    echo
else
    echo -e "${GREEN}✅ Parameter Store configured${NC}"
fi

# Verify Parameter Store is working
echo "🔍 Verifying Parameter Store access..."
if python3 scripts/test_parameter_store.py; then
    echo -e "${GREEN}✅ Parameter Store verified${NC}"
else
    echo -e "${RED}❌ Parameter Store verification failed${NC}"
    echo "Please fix the issues above and try again."
    exit 1
fi
echo

# Domain will be loaded from Parameter Store via load_secrets.sh
# Just verify it's set after loading secrets
export SSL_MODE="production"

# Load secrets for Docker Compose
echo "📥 Loading secrets from Parameter Store..."
if [ -f "load_secrets.sh" ]; then
    source load_secrets.sh
    echo -e "${GREEN}✅ Secrets loaded${NC}"
else
    echo -e "${RED}❌ load_secrets.sh not found${NC}"
    echo "Creating load_secrets.sh..."
    cat > load_secrets.sh << 'EOF'
#!/bin/bash
# Load secrets from Parameter Store into environment variables
# This script should be sourced before running docker-compose:
#   source load_secrets.sh
#   docker-compose -f docker-compose.prod.yml up -d
#
# SECURITY NOTE:
# The AWS credentials fetched here are passed to the container as environment variables.
# These credentials should have minimal IAM permissions - only ssm:GetParameter for /bmh/prod/*.

set -euo pipefail

REGION="sa-east-1"
export AWS_REGION="$REGION"

# Helper functions
get() { aws ssm get-parameter --name "$1" --with-decryption --query 'Parameter.Value' --output text --region "$REGION"; }
get_plain() { aws ssm get-parameter --name "$1" --query 'Parameter.Value' --output text --region "$REGION"; }

echo "Loading secrets from SSM..."

# Core app
# IMPORTANT: Always unset any existing credentials first to prevent partial credential errors
# This clears any stale credentials from previous failed runs. The AWS CLI will still work
# because it uses IAM role/aws configure credentials, not environment variables.
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY

# Fetch both into variables first (don't export yet)
AWS_ACCESS_KEY_ID="$(get /bmh/prod/aws-access-key | tr -d '\n\r')"
AWS_SECRET_ACCESS_KEY="$(get /bmh/prod/aws-secret-key | tr -d '\n\r')"

# NOW export both together atomically
export AWS_ACCESS_KEY_ID
export AWS_SECRET_ACCESS_KEY

# Database and Redis secrets (needed by docker-compose)
export DB_USER="$(get_plain /bmh/prod/db-user)"
export DB_PASSWORD="$(get /bmh/prod/db-password)"
export DB_ROOT_PASSWORD="$(get /bmh/prod/db-root-password)"
export REDIS_PASSWORD="$(get /bmh/prod/redis-password)"

# Domain
export DOMAIN="$(get_plain /bmh/prod/domain)"

echo "✅ Secrets loaded into environment"
EOF
    chmod +x load_secrets.sh
    source load_secrets.sh
    echo -e "${GREEN}✅ Secrets loaded${NC}"
fi

# Verify DOMAIN is set (use ${DOMAIN:-} to avoid unbound variable when set -u is in effect)
if [ -z "${DOMAIN:-}" ]; then
    echo -e "${RED}❌ DOMAIN not found in Parameter Store${NC}"
    echo "Please add it to Parameter Store:"
    echo "  aws ssm put-parameter --name /bmh/prod/domain --value 'yourdomain.com' --type String --region sa-east-1"
    echo "Or ensure load_secrets.sh fetches and exports DOMAIN from /bmh/prod/domain, then: source load_secrets.sh"
    exit 1
fi

echo -e "${GREEN}✅ Domain configured: ${DOMAIN}${NC}"
echo

# Set static file version for cache busting (use git commit or timestamp)
if [ -d ".git" ]; then
    STATIC_FILE_VERSION=$(git rev-parse --short HEAD 2>/dev/null || echo "")
fi
if [ -z "$STATIC_FILE_VERSION" ]; then
    STATIC_FILE_VERSION=$(date +%Y%m%d-%H%M%S)
fi
export STATIC_FILE_VERSION="$STATIC_FILE_VERSION"
echo "📦 Static file version: $STATIC_FILE_VERSION"
echo

# Create necessary directories with proper permissions
echo "📁 Creating necessary directories..."
mkdir -p ./logs
mkdir -p ./backups
mkdir -p ./nginx/ssl
# Certbot dir may be root-owned from a previous run; create with sudo and chown if needed
if ! mkdir -p ./nginx/certbot/.well-known/acme-challenge 2>/dev/null; then
    echo "Creating nginx/certbot directories with sudo (permission fix)..."
    sudo mkdir -p ./nginx/certbot/.well-known/acme-challenge
    sudo chown -R "$(whoami):$(whoami)" ./nginx/certbot
fi
mkdir -p ./app/static/tmp  # For PDF generation and temporary files

# Set permissions for directories
# Logs and backups: writable by current user (will be fixed by docker-entrypoint.sh in container)
chmod 755 ./logs ./backups 2>/dev/null || true

# SSL directory: readable by nginx container (needs to be accessible)
# Note: SSL certs may be owned by root if generated with sudo, but nginx container runs as nginx user
# We'll set permissions to allow group/other read if needed
chmod 755 ./nginx/ssl 2>/dev/null || true

# Certbot webroot: needs to be writable for Let's Encrypt challenges
chmod 755 ./nginx/certbot 2>/dev/null || true
chmod 755 ./nginx/certbot/.well-known 2>/dev/null || true
chmod 755 ./nginx/certbot/.well-known/acme-challenge 2>/dev/null || true

# Temp directory for PDF generation: needs to be writable by app container
chmod 777 ./app/static/tmp 2>/dev/null || true

echo -e "${GREEN}✅ Directories created${NC}"
echo

# Check SSL certificates (flat cert.pem/key.pem or Let's Encrypt layout)
echo "🔒 Checking SSL certificates..."
SSL_CERT="./nginx/ssl/cert.pem"
SSL_KEY="./nginx/ssl/key.pem"
SSL_LE_CERT="./nginx/ssl/live/${DOMAIN}/fullchain.pem"
SSL_LE_KEY="./nginx/ssl/live/${DOMAIN}/privkey.pem"

# If only LE layout exists, create symlinks so nginx and start-nginx.sh find certs
if [ ! -f "$SSL_CERT" ] && [ -f "$SSL_LE_CERT" ] && [ -f "$SSL_LE_KEY" ]; then
    echo "Using Let's Encrypt layout; creating cert.pem/key.pem symlinks..."
    ln -sf "live/${DOMAIN}/fullchain.pem" ./nginx/ssl/cert.pem
    ln -sf "live/${DOMAIN}/privkey.pem" ./nginx/ssl/key.pem
fi

if [ ! -f "$SSL_CERT" ] || [ ! -f "$SSL_KEY" ]; then
    echo -e "${YELLOW}⚠️  SSL certificates not found${NC}"
    echo "SSL certificates are required for production deployment."
    echo "Choose an option:"
    echo "  1. Generate SSL certificates now (recommended)"
    echo "  2. Deploy without SSL (will use self-signed certs)"
    echo "  3. Exit and generate SSL certificates manually"
    echo
    read -p "Enter choice (1-3): " ssl_choice
    
    case $ssl_choice in
        1)
            echo "🔒 Generating SSL certificates for $DOMAIN..."
            ./scripts/generate-ssl.sh "$DOMAIN"
            if [ $? -eq 0 ]; then
                echo -e "${GREEN}✅ SSL certificates generated${NC}"
            else
                echo -e "${RED}❌ SSL certificate generation failed${NC}"
                echo "You can try again later with: ./scripts/generate-ssl.sh $DOMAIN"
                exit 1
            fi
            ;;
        2)
            echo -e "${YELLOW}⚠️  Deploying with self-signed certificates${NC}"
            echo "This will work but browsers will show security warnings."
            # Generate self-signed certificates
            mkdir -p ./nginx/ssl
            openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
                -keyout ./nginx/ssl/key.pem \
                -out ./nginx/ssl/cert.pem \
                -subj "/C=BR/ST=SP/L=SaoPaulo/O=BMH/OU=IT/CN=$DOMAIN" \
                -addext "subjectAltName=DNS:$DOMAIN"
            echo -e "${GREEN}✅ Self-signed certificates generated${NC}"
            ;;
        3)
            echo "Exiting. Generate SSL certificates manually:"
            echo "  ./scripts/generate-ssl.sh $DOMAIN"
            echo "Then run this deployment script again."
            exit 0
            ;;
        *)
            echo "Invalid choice. Exiting."
            exit 1
            ;;
    esac
else
    echo -e "${GREEN}✅ SSL certificates found${NC}"
    # Ensure SSL certificates are readable (may be owned by root if generated with sudo)
    # Nginx container needs to read them, so ensure permissions allow it
    if [ -f "./nginx/ssl/cert.pem" ] && [ -f "./nginx/ssl/key.pem" ]; then
        # Try to make readable (non-destructive, only if needed)
        chmod 644 ./nginx/ssl/cert.pem 2>/dev/null || true
        chmod 600 ./nginx/ssl/key.pem 2>/dev/null || true
    fi
    # Also check Let's Encrypt structure
    if [ -d "./nginx/ssl/live" ]; then
        # Ensure Let's Encrypt directories are accessible
        find ./nginx/ssl/live -type d -exec chmod 755 {} \; 2>/dev/null || true
        find ./nginx/ssl/live -type f -name "*.pem" -exec chmod 644 {} \; 2>/dev/null || true
        find ./nginx/ssl/live -type f -name "privkey.pem" -exec chmod 600 {} \; 2>/dev/null || true
    fi
fi

# Deploy with Docker Compose (keepalive avoids SSH idle disconnect during long build)
echo "🐳 Deploying with Docker Compose..."
keepalive_pid=""
if [ -z "${STY:-}" ] && [ -z "${TMUX:-}" ]; then
    ( while true; do sleep 25; echo -n "."; done ) &
    keepalive_pid=$!
fi
docker-compose -f docker-compose.prod.yml up -d --build
[ -n "$keepalive_pid" ] && kill "$keepalive_pid" 2>/dev/null || true
echo

# Wait for services to be healthy
echo "⏳ Waiting for services to be healthy..."
wait_for_service_health() {
    local service_name=$1
    local max_attempts=${2:-30}
    local attempt=1
    
    while [ $attempt -le $max_attempts ]; do
        local health_status=$(docker-compose -f docker-compose.prod.yml ps $service_name 2>/dev/null | grep -o "(healthy)" || echo "")
        local status=$(docker-compose -f docker-compose.prod.yml ps $service_name 2>/dev/null | grep -o "Up" || echo "")
        
        if [ "$health_status" = "(healthy)" ] || ([ "$status" = "Up" ] && [ "$service_name" = "nginx" ]); then
            echo -e "${GREEN}✅ $service_name is healthy${NC}"
            return 0
        fi
        
        echo -n "."
        sleep 2
        attempt=$((attempt + 1))
    done
    
    echo
    echo -e "${YELLOW}⚠️  $service_name took longer than expected to become healthy${NC}"
    echo "Continuing anyway - check logs if issues occur"
    return 1
}

wait_for_service_health "db" 30
wait_for_service_health "redis" 20
wait_for_service_health "web" 40
# Nginx doesn't have healthcheck, just check if it's up
if docker-compose -f docker-compose.prod.yml ps nginx | grep -q "Up"; then
    echo -e "${GREEN}✅ nginx is running${NC}"
else
    echo -e "${YELLOW}⚠️  nginx is not running${NC}"
fi

echo
# Check service status
echo "🔍 Service status:"
docker-compose -f docker-compose.prod.yml ps
echo

# Database deployment using migrations (best practice)
echo "🗄️  Database schema deployment (migrations method)..."

# Deploy database schema using Flask-Migrate
echo "🏗️  Running database migrations..."
docker-compose -f docker-compose.prod.yml exec -T web flask db upgrade

if [ $? -ne 0 ]; then
    echo -e "${RED}❌ Database migration failed${NC}"
    exit 1
fi

echo "✅ Database migrations completed successfully"
echo

# Check if admin user exists (optional - just inform)
echo "👤 Checking admin users..."
ADMIN_COUNT=$(docker-compose -f docker-compose.prod.yml exec -T web flask list-admins 2>/dev/null | grep -c "^-" || echo "0")
if [ "$ADMIN_COUNT" -eq "0" ]; then
    echo -e "${YELLOW}⚠️  No admin users found${NC}"
    echo "Create an admin user with:"
    echo "  docker-compose -f docker-compose.prod.yml exec web flask create-admin --email admin@example.com --name 'Admin Name' --cpf '123.456.789-00'"
else
    echo -e "${GREEN}✅ Admin users found: $ADMIN_COUNT${NC}"
fi
echo

# Test application
echo "🧪 Testing application..."
echo "Testing internal health check..."
if docker-compose -f docker-compose.prod.yml exec -T web curl -f http://localhost:5000/health > /dev/null 2>&1; then
    echo -e "${GREEN}✅ Application is healthy${NC}"
else
    echo -e "${YELLOW}⚠️  Internal health check failed${NC}"
    echo "Check logs: docker-compose -f docker-compose.prod.yml logs web"
fi

# Test external access
echo "Testing external access..."
if curl -f http://localhost/health > /dev/null 2>&1; then
    echo -e "${GREEN}✅ Nginx proxy is working${NC}"
else
    echo -e "${YELLOW}⚠️  External access test failed (this is normal if SSL is not ready yet)${NC}"
fi

echo
echo "🎉 Deployment complete!"
echo
echo "📋 Next steps:"
echo "  • Check logs: docker-compose -f docker-compose.prod.yml logs -f"
echo "  • Access app: https://$DOMAIN"
echo "  • Configure monitoring and backups"
echo
echo "📚 Documentation:"
echo "  • PROD_DEPLOYMENT.md - Full deployment guide"
echo "  • SECRETS_MANAGEMENT.md - Managing secrets"
echo
