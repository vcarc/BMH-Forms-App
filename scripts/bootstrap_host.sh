#!/usr/bin/env bash
# First-time host setup, and the one-time move from the old blue/green layout.
# Prepares directories, certificates and the proxy image, then hands over to
# deploy.sh in maintenance mode. Safe to rerun.
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: scripts/bootstrap_host.sh IMAGE|--build

  IMAGE    Registry image to start with (commit tag or @sha256 digest).
  --build  Build the checked-out commit on this host.
EOF
}
case "${1:-}" in
    --help|-h) usage; exit 0 ;;
    ""|--rollback|--maintenance|--compatible-migrations) usage >&2; exit 2 ;;
    -*) [ "$1" = --build ] || { usage >&2; exit 2; } ;;
esac
[ "$#" -eq 1 ] || { usage >&2; exit 2; }

PROJECT_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$PROJECT_ROOT"
source scripts/lib/production.sh
STATE=$PROJECT_ROOT/.deploy
dc() { compose -f docker-compose.prod.yml "$@"; }

for command in docker aws curl git; do
    command -v "$command" >/dev/null || { echo "Missing host prerequisite: $command" >&2; exit 1; }
done
docker info >/dev/null || { echo 'Docker daemon is not running.' >&2; exit 1; }
compose version >/dev/null
docker buildx version >/dev/null || { echo 'Docker Buildx is required.' >&2; exit 1; }
engine=$(docker version -f '{{.Server.Version}}')
if [ "${engine%%.*}" -lt 25 ] 2>/dev/null; then
    echo "Docker Engine $engine is too old; 25 or newer is required (health-check start interval)." >&2
    exit 1
fi
aws sts get-caller-identity >/dev/null || { echo 'AWS CLI has no valid credentials; run aws configure.' >&2; exit 1; }

mkdir -p "$STATE"
if ! mkdir "$STATE/lock" 2>/dev/null; then
    echo 'Another deployment or backup owns .deploy/lock; inspect it before retrying.' >&2
    exit 1
fi
echo $$ > "$STATE/lock/pid"
trap 'release_deployment_lock "$STATE"' EXIT

load_production_secrets
[ -n "${DOMAIN:-}" ] || { echo 'DOMAIN is missing from Parameter Store (/bmh/prod/domain).' >&2; exit 1; }
dc config --quiet

mkdir -p logs backups nginx/ssl
if ! mkdir -p nginx/certbot/.well-known/acme-challenge 2>/dev/null; then
    # Earlier certbot runs may have left root-owned directories.
    sudo mkdir -p nginx/certbot/.well-known/acme-challenge
    sudo chown -R "$(id -un):$(id -gn)" nginx/certbot
fi
chmod 755 logs backups nginx/ssl nginx/certbot nginx/certbot/.well-known nginx/certbot/.well-known/acme-challenge

# nginx reads flat cert.pem/key.pem; for Let's Encrypt they link into live/.
if { [ ! -f nginx/ssl/cert.pem ] || [ ! -f nginx/ssl/key.pem ]; } &&
    [ -f "nginx/ssl/live/$DOMAIN/fullchain.pem" ] && [ -f "nginx/ssl/live/$DOMAIN/privkey.pem" ]; then
    ln -sf "live/$DOMAIN/fullchain.pem" nginx/ssl/cert.pem
    ln -sf "live/$DOMAIN/privkey.pem" nginx/ssl/key.pem
fi
temporary_certificate=false
if [ ! -f nginx/ssl/cert.pem ] || [ ! -f nginx/ssl/key.pem ]; then
    echo 'No certificate yet; creating a temporary self-signed one so nginx can start.'
    openssl req -x509 -nodes -days 30 -newkey rsa:2048 \
        -keyout nginx/ssl/key.pem -out nginx/ssl/cert.pem \
        -subj "/CN=$DOMAIN" -addext "subjectAltName=DNS:$DOMAIN" 2>/dev/null
    temporary_certificate=true
fi
chmod 644 nginx/ssl/cert.pem 2>/dev/null || true
chmod 600 nginx/ssl/key.pem 2>/dev/null || true

if [ "$1" = --build ]; then
    image=$(build_release_image)
else
    image=$1
    docker image inspect "$image" >/dev/null 2>&1 || docker pull "$image"
fi
# Reject an invalid candidate before changing any running service.
image_release "$image" >/dev/null
mkdir -p "$STATE/assets"
chmod 755 "$STATE/assets"
# Keep a named reference to the installed legacy proxy image before rebuilding
# its usual tag. Together with routing/assets this permits supervised recovery.
if [ -f "$STATE/active" ] && [ ! -f "$STATE/legacy-recovery/proxy-image" ]; then
    legacy_proxy=$(dc ps -a -q nginx)
    if [ -n "$legacy_proxy" ]; then
        mkdir -p "$STATE/legacy-recovery"
        docker image tag "$(docker inspect -f '{{.Image}}' "$legacy_proxy")" bmh-legacy-proxy:recovery
        printf '%s\n' bmh-legacy-proxy:recovery > "$STATE/legacy-recovery/proxy-image"
    fi
fi
dc build nginx

# Planned downtime may stop legacy services, but never destroy their recovery
# resources before the replacement has passed its public smoke check.
if [ -f "$STATE/active" ]; then
    echo 'Pausing the previous release layout; recovery images, records and assets are retained.'
    for record in active previous; do
        [ -f "$STATE/$record" ] || continue
        read -r _ _ container < "$STATE/$record"
        [ -z "${container:-}" ] || docker stop --time 150 "$container" >/dev/null
    done
    # Recreate only the proxy to attach the new asset mount. Keep legacy app
    # containers/images and routing files for supervised recovery if cutover fails.
    dc rm -s -f nginx
fi

if [ "$temporary_certificate" = true ]; then
    export BMH_SMOKE_INSECURE=1
    echo "After the deploy finishes, replace the temporary certificate: ./scripts/generate-ssl.sh $DOMAIN"
fi
# exec keeps this PID, so deploy.sh inherits the lock without a gap.
trap - EXIT
exec bash "$PROJECT_ROOT/scripts/deploy.sh" "$image" --maintenance
