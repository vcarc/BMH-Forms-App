#!/bin/bash

# BMH Forms App - Production Deployment Script for AWS Lightsail
# This script handles the complete deployment process

set -e  # Exit on any error

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Configuration
APP_NAME="bmh-forms-app"
BACKUP_DIR="./backups"
LOG_FILE="./deployment.log"

# Functions
log() {
    echo -e "${BLUE}[$(date +'%Y-%m-%d %H:%M:%S')]${NC} $1" | tee -a $LOG_FILE
}

success() {
    echo -e "${GREEN}✅ $1${NC}" | tee -a $LOG_FILE
}

warning() {
    echo -e "${YELLOW}⚠️  $1${NC}" | tee -a $LOG_FILE
}

error() {
    echo -e "${RED}❌ $1${NC}" | tee -a $LOG_FILE
    exit 1
}

# Check if running as root
check_root() {
    if [[ $EUID -eq 0 ]]; then
        error "This script should not be run as root for security reasons"
    fi
}

# Check prerequisites
check_prerequisites() {
    log "Checking prerequisites..."
    
    # Check if Docker is installed
    if ! command -v docker &> /dev/null; then
        error "Docker is not installed. Please install Docker first."
    fi
    
    # Check if Docker Compose is installed
    if ! command -v docker-compose &> /dev/null; then
        error "Docker Compose is not installed. Please install Docker Compose first."
    fi
    
    # Check if setup-env.sh is executable
    if [ ! -x "./setup-env.sh" ]; then
        log "Making setup-env.sh executable..."
        chmod +x ./setup-env.sh
    fi
    
    # Check if .env.prod exists, if not, run setup
    if [ ! -f ".env.prod" ]; then
        warning ".env.prod file not found."
        echo -n "Do you want to run the environment setup script? (Y/n): "
        read -r response
        if [[ "$response" =~ ^[Nn]$ ]]; then
            error ".env.prod file is required for deployment"
        else
            log "Running environment setup..."
            ./setup-env.sh
        fi
    fi
    
    success "Prerequisites check passed"
}

# Create necessary directories
create_directories() {
    log "Creating necessary directories..."
    
    mkdir -p $BACKUP_DIR
    mkdir -p logs
    mkdir -p app/static/tmp
    
    success "Directories created"
}

# Backup existing data
backup_data() {
    log "Creating backup of existing data..."
    
    BACKUP_TIMESTAMP=$(date +'%Y%m%d_%H%M%S')
    BACKUP_FILE="$BACKUP_DIR/backup_$BACKUP_TIMESTAMP"
    
    # Backup database if it exists
    if docker-compose -f docker-compose.prod.yml ps db | grep -q "Up"; then
        log "Backing up database..."
        docker-compose -f docker-compose.prod.yml exec -T db mysqldump -u root -p${DB_ROOT_PASSWORD} bmh_db > "${BACKUP_FILE}.sql"
        success "Database backed up to ${BACKUP_FILE}.sql"
    fi
    
    # Backup logs
    if [ -d "logs" ]; then
        log "Backing up logs..."
        tar -czf "${BACKUP_FILE}_logs.tar.gz" logs/
        success "Logs backed up to ${BACKUP_FILE}_logs.tar.gz"
    fi
}

# Pull latest code (if using git)
pull_latest_code() {
    if [ -d ".git" ]; then
        log "Pulling latest code from git..."
        git pull origin main
        success "Code updated"
    else
        warning "Not a git repository, skipping code update"
    fi
}

# Wait for service to be healthy
wait_for_service_health() {
    local service_name=$1
    local max_attempts=${2:-30}
    local attempt=1
    
    log "Waiting for $service_name to be healthy..."
    
    while [ $attempt -le $max_attempts ]; do
        local health_status=$(docker-compose -f docker-compose.prod.yml ps $service_name 2>/dev/null | grep -o "(healthy)" || echo "")
        
        if [ "$health_status" = "(healthy)" ]; then
            success "$service_name is healthy"
            return 0
        fi
        
        echo -n "."
        sleep 2
        attempt=$((attempt + 1))
    done
    
    echo
    error "$service_name failed to become healthy after $((max_attempts * 2)) seconds"
    return 1
}

# Build and deploy
deploy_application() {
    log "Building and deploying application..."
    
    # Stop existing containers
    log "Stopping existing containers..."
    docker-compose -f docker-compose.prod.yml down
    
    # Build new images
    log "Building production images..."
    docker-compose -f docker-compose.prod.yml build --no-cache
    
    # Start services
    log "Starting services..."
    docker-compose -f docker-compose.prod.yml up -d
    
    # Wait for each service to be healthy
    wait_for_service_health "db" 30
    wait_for_service_health "redis" 20
    wait_for_service_health "web" 40
    wait_for_service_health "nginx" 20
    
    success "All services started successfully"
}

# Run database migrations
run_migrations() {
    log "Running database migrations..."
    
    # Database should already be healthy from deploy_application
    # But wait a moment for any final initialization
    sleep 5
    
    # Run migrations
    if docker-compose -f docker-compose.prod.yml exec -T web flask db upgrade; then
        success "Database migrations completed"
    else
        error "Database migrations failed"
    fi
}

# Warm up application caches
warm_cache() {
    log "Warming up application caches..."
    
    # Application should be healthy, but give it a moment
    sleep 3
    
    # Load deployment token from .env.prod
    if [ -f ".env.prod" ]; then
        DEPLOYMENT_TOKEN=$(grep "^DEPLOYMENT_TOKEN=" .env.prod | cut -d '=' -f 2-)
    fi
    
    # Warm up caches with deployment token (use HTTPS in production)
    if [ -n "$DEPLOYMENT_TOKEN" ]; then
        # Try HTTPS first, fallback to HTTP
        if curl -k -X POST -H "X-Deployment-Token: $DEPLOYMENT_TOKEN" https://localhost/admin/cache/warm > /dev/null 2>&1; then
            success "Cache warming completed (HTTPS)"
        elif curl -X POST -H "X-Deployment-Token: $DEPLOYMENT_TOKEN" http://localhost/admin/cache/warm > /dev/null 2>&1; then
            success "Cache warming completed (HTTP)"
        else
            warning "Cache warming failed (non-critical) - will be warmed on first use"
        fi
    else
        warning "DEPLOYMENT_TOKEN not found - skipping cache warming (will warm on first use)"
    fi
}

# Final health check
health_check() {
    log "Performing final health check..."
    
    local max_attempts=15
    local attempt=1
    
    while [ $attempt -le $max_attempts ]; do
        # Try HTTPS first, fallback to HTTP
        if curl -k -f https://localhost/ > /dev/null 2>&1; then
            success "Application health check passed (HTTPS)"
            return 0
        elif curl -f http://localhost/ > /dev/null 2>&1; then
            success "Application health check passed (HTTP)"
            return 0
        fi
        
        echo -n "."
        sleep 2
        attempt=$((attempt + 1))
    done
    
    echo
    error "Application health check failed after $((max_attempts * 2)) seconds"
    return 1
}

# Cleanup old images
cleanup() {
    log "Cleaning up old Docker images..."
    
    # Remove unused images
    docker image prune -f
    
    # Remove old backups (keep last 5)
    if [ -d "$BACKUP_DIR" ]; then
        cd $BACKUP_DIR
        ls -t backup_*.sql 2>/dev/null | tail -n +6 | xargs -r rm
        ls -t backup_*_logs.tar.gz 2>/dev/null | tail -n +6 | xargs -r rm
        cd ..
    fi
    
    success "Cleanup completed"
}

# Main deployment function
main() {
    log "Starting BMH Forms App deployment..."
    
    check_root
    check_prerequisites
    create_directories
    backup_data
    pull_latest_code
    deploy_application
    run_migrations
    warm_cache
    health_check
    cleanup
    
    success "Deployment completed successfully!"
    log "Application is available at: https://localhost (or http://localhost)"
    log "Note: /health endpoint is blocked for security (internal use only)"
}

# Run main function
main "$@"
