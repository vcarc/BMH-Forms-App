#!/bin/bash
set -e

echo "🚀 BMH Forms App - Production Deployment Script"
echo "=============================================="
echo

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# Check if we're in the right directory
if [ ! -f "docker-compose.prod.yml" ]; then
    echo -e "${RED}❌ Error: docker-compose.prod.yml not found${NC}"
    echo "Please run this script from the project root directory"
    exit 1
fi

# Check AWS CLI
echo "🔍 Checking AWS CLI configuration..."
if ! aws sts get-caller-identity > /dev/null 2>&1; then
    echo -e "${RED}❌ AWS CLI not configured or no valid credentials${NC}"
    echo "Please run: aws configure"
    exit 1
fi
echo -e "${GREEN}✅ AWS CLI configured${NC}"
echo

# Check if Parameter Store is set up
echo "🔍 Checking Parameter Store setup..."
if ! python3 scripts/test_parameter_store.py > /dev/null 2>&1; then
    echo -e "${YELLOW}⚠️  Parameter Store not set up yet${NC}"
    echo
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

# Set domain configuration
echo "🌐 Setting domain configuration..."
if [ -z "$DOMAIN" ]; then
    echo "Domain not specified. Please provide a domain:"
    echo "Usage: DOMAIN=yourdomain.com ./scripts/deploy_production.sh"
    echo "Or set it interactively:"
    read -p "Enter your domain (e.g., forms.casadosinsights.com.br): " DOMAIN
fi

if [ -z "$DOMAIN" ]; then
    echo -e "${RED}❌ Domain is required${NC}"
    exit 1
fi

export DOMAIN="$DOMAIN"
export SSL_MODE="production"
echo -e "${GREEN}✅ Domain configured: $DOMAIN${NC}"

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

echo "✅ Secrets loaded into environment"
EOF
    chmod +x load_secrets.sh
    source load_secrets.sh
    echo -e "${GREEN}✅ Secrets loaded${NC}"
fi
echo

# Check SSL certificates
echo "🔒 Checking SSL certificates..."
SSL_CERT="./nginx/ssl/cert.pem"
SSL_KEY="./nginx/ssl/key.pem"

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
fi

# Deploy with Docker Compose
echo "🐳 Deploying with Docker Compose..."
docker-compose -f docker-compose.prod.yml up -d --build

# Wait for services to be healthy
echo "⏳ Waiting for services to start..."
sleep 10

# Check service status
echo "🔍 Checking service status..."
docker-compose -f docker-compose.prod.yml ps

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
