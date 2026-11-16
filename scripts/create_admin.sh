#!/bin/bash
# Create an administrator using a one-off container from the active release.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

cd "$PROJECT_ROOT"
source "$SCRIPT_DIR/lib/deployment.sh"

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

select_active_release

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
if compose -f docker-compose.prod.yml run --rm --no-deps \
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

