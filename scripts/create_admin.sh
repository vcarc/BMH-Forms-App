#!/bin/bash
# Create an administrator using a one-off container from the active release.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

cd "$PROJECT_ROOT"
[ -f .env ] || { echo 'Missing .env: the server is not configured. Run the Configure step first.' >&2; exit 1; }

dc() { docker compose --env-file versions.env --env-file .env "$@"; }

# Check if required arguments provided
if [ $# -lt 3 ]; then
    echo "Usage: $0 <email> <name> <cpf> [password] [options]"
    echo ""
    echo "Required:"
    echo "  email    - Admin user email address"
    echo "  name     - Admin user full name"
    echo "  cpf      - Admin user CPF (format: 123.456.789-00)"
    echo ""
    echo "Optional:"
    echo "  password - Admin user password (if not provided, user will be pre-registered)"
    echo ""
    echo "Flags:"
    echo "  --password-stdin     - Read the password from standard input (recommended)"
    echo "  --cvs-member         - Mark user as CVS member"
    echo "  --skip-confirmation  - Skip email confirmation (user can login immediately)"
    echo ""
    echo "Examples:"
    echo "  printf '%s\n' \"\$admin_password\" | $0 admin@example.com 'Admin Name' '123.456.789-00' --password-stdin --skip-confirmation"
    echo "  $0 admin@example.com 'Admin Name' '123.456.789-00' --cvs-member --skip-confirmation"
    exit 1
fi

# Run the image the web container runs now; without one, Compose falls back to the local image.
web=$(dc -f docker-compose.prod.yml ps -q web | head -n 1)
if [ -n "$web" ]; then
    BMH_APP_IMAGE=$(docker inspect -f '{{.Config.Image}}' "$web")
    export BMH_APP_IMAGE
fi

EMAIL="$1"
NAME="$2"
CPF="$3"
shift 3

# Build command arguments array
ARGS=("flask" "create-admin" "--email" "$EMAIL" "--name" "$NAME" "--cpf" "$CPF")

# Add password if provided (next argument is not a flag)
if [ $# -gt 0 ] && [[ ! "$1" =~ ^-- ]]; then
    ARGS+=("--password" "$1")
    shift
fi

# Add remaining flags
while [ $# -gt 0 ]; do
    ARGS+=("$1")
    shift
done

echo "Creating admin user..."
echo "Email: $EMAIL"
echo "Name: $NAME"
echo "CPF: $CPF"
echo ""

# Run in one-off container with no TTY
if dc -f docker-compose.prod.yml run --rm --no-deps \
    -T \
    -e APP_ENV=production \
    -e FLASK_DEBUG=0 \
    web "${ARGS[@]}"; then
    echo ""
    echo "Admin user created successfully!"
else
    EXIT_CODE=$?
    echo ""
    echo "Failed to create admin user (exit code: $EXIT_CODE)"
    exit $EXIT_CODE
fi

