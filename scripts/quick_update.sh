#!/bin/bash
# Quick update script for production - use after git pull
# Sets STATIC_FILE_VERSION and rebuilds web container

set -e

echo "🔄 Quick Production Update"
echo "=========================="
echo

# Set static file version for cache busting
if [ -d ".git" ] && command -v git &> /dev/null; then
    STATIC_FILE_VERSION=$(git rev-parse --short HEAD 2>/dev/null || echo "")
    if [ -z "$STATIC_FILE_VERSION" ]; then
        STATIC_FILE_VERSION=$(date +%Y%m%d-%H%M%S)
    fi
else
    STATIC_FILE_VERSION=$(date +%Y%m%d-%H%M%S)
fi
export STATIC_FILE_VERSION="$STATIC_FILE_VERSION"
echo "✅ Static file version: $STATIC_FILE_VERSION"
echo

# Load secrets (required for docker-compose)
if [ -f "load_secrets.sh" ]; then
    echo "📥 Loading secrets..."
    source load_secrets.sh
    echo "✅ Secrets loaded"
    echo
else
    echo "⚠️  Warning: load_secrets.sh not found"
    echo "   Make sure secrets are exported manually"
    echo
fi



# Rebuild and restart web + nginx containers (nginx bakes static files into its image)
echo "🐳 Rebuilding web and nginx containers..."
docker compose -f docker-compose.prod.yml build --no-cache web nginx
docker compose -f docker-compose.prod.yml up -d --no-deps --force-recreate web nginx

echo
echo "✅ Update complete!"
echo "   Version: $STATIC_FILE_VERSION"
echo "   Check logs: docker compose -f docker-compose.prod.yml logs -f web nginx"








