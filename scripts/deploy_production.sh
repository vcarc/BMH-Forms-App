#!/bin/bash
set -euo pipefail

# Initialized installations use blue/green updates and explicit rollback.
DISPATCH_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
if [ "${1:-}" = --setup-backups ]; then
    [ "$#" -eq 1 ] || { echo 'Usage: ./deploy.sh --setup-backups' >&2; exit 2; }
    PROJECT_ROOT=$DISPATCH_ROOT
    cd "$PROJECT_ROOT"
    source "$PROJECT_ROOT/scripts/lib/production.sh"
    setup_production_backups
    exit 0
fi
if [ -f "$DISPATCH_ROOT/.deploy/active" ]; then
    exec bash "$DISPATCH_ROOT/scripts/deploy_release.sh" "$@"
fi

case "${1:-}" in
    "") ;;
    --help|-h)
        echo "Usage: $0 [--setup-backups]"
        echo "--setup-backups: commission host backups without deploying the application."
        echo "Build, back up, apply pending migrations, start services and check health."
        exit 0
        ;;
    *) echo "Unknown argument: $1. Use --help." >&2; exit 2 ;;
esac
if [ "$#" -ne 0 ]; then
    echo "Unexpected arguments. Use --help." >&2
    exit 2
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$PROJECT_ROOT"
source "$SCRIPT_DIR/lib/production.sh"

mkdir -p "$PROJECT_ROOT/.deploy"
if ! mkdir "$PROJECT_ROOT/.deploy/lock" 2>/dev/null; then
    echo 'Another deployment owns .deploy/lock; inspect it before retrying.' >&2
    exit 1
fi
echo $$ > "$PROJECT_ROOT/.deploy/lock/pid"
trap 'release_deployment_lock "$PROJECT_ROOT/.deploy"' EXIT

echo "🚀 BMH Forms App - Production Deployment Script"
echo "=============================================="
echo
echo "This script handles full production deployment:"
echo "  • First-time setup (Parameter Store, SSL, directories)"
echo "  • Code updates (rebuilds containers, runs migrations)"
echo "  • Existing ./scripts/quick_update.sh delegates to this same migration-safe flow"
echo

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# SSH disconnect resilience: suggest screen/tmux if not already inside one
if [ -z "${STY:-}" ] && [ -z "${TMUX:-}" ]; then
    echo -e "${YELLOW}💡 Tip: Deployment can take several minutes. To avoid SSH disconnect, run in screen or tmux:${NC}"
    echo "   screen -S deploy    # then: cd \"$PROJECT_ROOT\" && ./scripts/deploy_production.sh"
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

if ! compose version >/dev/null 2>&1; then
    echo -e "${RED}❌ Docker Compose is not installed${NC}"
    echo "Please install Docker Compose first: https://docs.docker.com/compose/install/"
    exit 1
fi

if ! docker buildx version >/dev/null 2>&1; then
    echo "Docker Buildx is required for isolated release builds and cache cleanup." >&2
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

# Parameters are provisioned separately in Systems Manager Parameter Store.
# The AWS CLI loader below validates host parameters. The one-off application
# initializer validates application parameters inside the release image.
# Normal deployment needs neither host Python/boto3 nor provisioning permissions.

# Domain will be loaded from Parameter Store via load_secrets.sh
# Just verify it's set after loading secrets
export SSL_MODE="production"

# Load the maintained loader, respecting an existing host-specific override.
load_production_secrets

# Verify DOMAIN is set (use ${DOMAIN:-} to avoid unbound variable when set -u is in effect)
if [ -z "${DOMAIN:-}" ]; then
    echo -e "${RED}❌ DOMAIN not found in Parameter Store${NC}"
    echo "Please add it to Parameter Store:"
    echo "  aws ssm put-parameter --name /bmh/prod/domain --value 'yourdomain.com' --type String --region \"${AWS_REGION}\""
    echo "Or ensure load_secrets.sh fetches and exports DOMAIN from /bmh/prod/domain, then: source load_secrets.sh"
    exit 1
fi

echo -e "${GREEN}✅ Domain configured: ${DOMAIN}${NC}"
echo

compose -f docker-compose.prod.yml config --quiet

set_static_file_version
echo "📦 Static file version: $STATIC_FILE_VERSION"
echo

wait_for_service_health() {
    local service_name=$1
    local attempts=${2:-40}
    local attempt
    for ((attempt=1; attempt<=attempts; attempt++)); do
        if compose -f docker-compose.prod.yml ps "$service_name" | grep -q "(healthy)"; then
            # mysqladmin can report a temporary initialization server as alive.
            # Require the configured application user/database over TCP as well.
            if [ "$service_name" != db ] || compose -f docker-compose.prod.yml exec -T db sh -c 'MYSQL_PWD="$MYSQL_PASSWORD" mysql --protocol=TCP -h127.0.0.1 -u"$MYSQL_USER" "$MYSQL_DATABASE" -e "SELECT 1"' >/dev/null 2>&1; then
                return 0
            fi
        fi
        sleep 2
    done
    echo "Error: $service_name did not become healthy; deployment stopped." >&2
    return 1
}

check_production_health() {
    wait_for_service_health web
    wait_for_service_health scheduler
    if ! compose -f docker-compose.prod.yml exec -T web curl -f http://localhost:5000/health; then
        echo "Error: application health check failed." >&2
        return 1
    fi
    # Nginx may need a moment after recreation to accept connections.
    if ! curl "$@" --retry 5 --retry-connrefused --retry-delay 2 \
        --connect-timeout 5 --max-time 10 \
        --resolve "$DOMAIN:443:127.0.0.1" "https://$DOMAIN/login" >/dev/null; then
        echo "Error: public HTTPS login check failed; inspect nginx/certificate logs." >&2
        return 1
    fi
}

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
# PDF/import temporary files are created inside the app container via tempfile.
# Production does not bind-mount the host's app/static/tmp directory.

# Set permissions for directories
# Host logs/backups stay under the existing checkout; application logs default
# to container stdout. Image-owned writable directories are set in Dockerfile.prod.
chmod 755 ./logs ./backups 2>/dev/null || true

# SSL directory: readable by nginx container (needs to be accessible)
# Note: SSL certs may be owned by root if generated with sudo, but nginx container runs as nginx user
# We'll set permissions to allow group/other read if needed
chmod 755 ./nginx/ssl 2>/dev/null || true

# Certbot webroot: needs to be writable for Let's Encrypt challenges
chmod 755 ./nginx/certbot 2>/dev/null || true
chmod 755 ./nginx/certbot/.well-known 2>/dev/null || true
chmod 755 ./nginx/certbot/.well-known/acme-challenge 2>/dev/null || true

echo -e "${GREEN}✅ Directories created${NC}"
echo

# Build the selected release before interrupting any application workers.
assert_release_memory
assert_release_disk "$PROJECT_ROOT"
bootstrap_project=${COMPOSE_PROJECT_NAME:-$(basename "$PROJECT_ROOT" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-')}
bootstrap_builder=bmh-$bootstrap_project
prepare_release_builder "$bootstrap_builder" "$PROJECT_ROOT/.deploy"
trap 'status=$?; finish_release_build "$bootstrap_builder" || true; release_deployment_lock "$PROJECT_ROOT/.deploy"; exit "$status"' EXIT
export BMH_APP_IMAGE=bmh-production-app:local BMH_NGINX_IMAGE=bmh-production-nginx:local
docker buildx build --builder "$bootstrap_builder" --load -f Dockerfile.prod -t "$BMH_APP_IMAGE" .
docker buildx build --builder "$bootstrap_builder" --load -f nginx/prod/Dockerfile -t "$BMH_NGINX_IMAGE" .
finish_release_build "$bootstrap_builder"
trap 'release_deployment_lock "$PROJECT_ROOT/.deploy"' EXIT
compose -f docker-compose.prod.yml up -d db redis
wait_for_service_health db
wait_for_service_health redis

# Full schema-changing deployments use a maintenance window on this single host.
# No volume is deleted. On failure leave workers stopped for explicit recovery.
compose -f docker-compose.prod.yml stop web scheduler
BMH_DEPLOY_LOCK_PID=$$ bash "$SCRIPT_DIR/run_migrations_safe.sh"

# Application processes start only after successful schema validation.
compose -f docker-compose.prod.yml up -d --no-deps web phpmyadmin
wait_for_service_health web

# Check SSL certificates (flat cert.pem/key.pem or Let's Encrypt layout)
https_health_options=(--fail --silent --show-error)
echo "🔒 Checking SSL certificates..."
SSL_CERT="./nginx/ssl/cert.pem"
SSL_KEY="./nginx/ssl/key.pem"
SSL_LE_CERT="./nginx/ssl/live/${DOMAIN}/fullchain.pem"
SSL_LE_KEY="./nginx/ssl/live/${DOMAIN}/privkey.pem"

# If only LE layout exists, create symlinks so nginx and start-nginx.sh find certs
if { [ ! -f "$SSL_CERT" ] || [ ! -f "$SSL_KEY" ]; } && [ -f "$SSL_LE_CERT" ] && [ -f "$SSL_LE_KEY" ]; then
    echo "Using Let's Encrypt layout; creating cert.pem/key.pem symlinks..."
    ln -sf "live/${DOMAIN}/fullchain.pem" ./nginx/ssl/cert.pem
    ln -sf "live/${DOMAIN}/privkey.pem" ./nginx/ssl/key.pem
fi

if [ ! -f "$SSL_CERT" ] || [ ! -f "$SSL_KEY" ]; then
    echo -e "${YELLOW}⚠️  SSL certificates not found${NC}"
    echo "SSL certificates are required for production deployment."
    echo "Choose an option:"
    echo "  1. Generate SSL certificates now (recommended)"
    echo "  2. Use a temporary self-signed certificate"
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
            https_health_options+=(--insecure)
            export BMH_INITIAL_INSECURE=1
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

# Start remaining services, including the existing certificate renewal loop.
compose -f docker-compose.prod.yml up -d
# Refresh upstream DNS after replacing web, even if the nginx image is unchanged.
compose -f docker-compose.prod.yml up -d --no-deps --force-recreate nginx
check_production_health "${https_health_options[@]}"

echo "Deployment complete! https://$DOMAIN"
echo "Create an administrator explicitly with ./scripts/create_admin_safe.sh (see docs/PROD_DEPLOYMENT.md)."

# First-time transition to the stable proxy/release layout. Existing volumes stay.
exec bash "$SCRIPT_DIR/deploy_release.sh" --initialize
