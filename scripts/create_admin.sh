#!/usr/bin/env bash
# Create an administrator using a one-off container from the active release.
set -euo pipefail

die() { echo "$*" >&2; exit 1; }

usage() {
    cat >&2 <<'USAGE'
Usage: scripts/create_admin.sh EMAIL NAME CPF [--password-stdin] [--cvs-member]

  EMAIL, NAME, CPF  The administrator; the CPF has the format 123.456.789-00.
  --password-stdin  Read the password from standard input. Without it the user is only pre-registered.
  --cvs-member      Mark the user as a CVS member.

Example:
  printf '%s\n' "$admin_password" | scripts/create_admin.sh admin@example.com 'Admin Name' '123.456.789-00' --password-stdin
USAGE
    exit 2
}

dc() { docker compose -f docker-compose.prod.yml --env-file versions.env --env-file .env "$@"; }

[ "$#" -ge 3 ] || usage
for argument in "${@:4}"; do
    # Only these two. A password on the command line would show in the process list and the shell history.
    case "$argument" in --password-stdin | --cvs-member) ;; *) usage ;; esac
done

cd "$(dirname "${BASH_SOURCE[0]}")/.."
[ -f .env ] || die 'Missing .env: the server is not configured. Run the Configure step first.'

# Run the image the web container runs now.
web=$(dc ps -q web | head -n 1)
[ -n "$web" ] || die 'No web container is running; deploy first.'
BMH_APP_IMAGE=$(docker inspect -f '{{.Config.Image}}' "$web")
export BMH_APP_IMAGE

ARGS=(flask create-admin --email "$1" --name "$2" --cpf "$3" "${@:4}")

echo "Creating the administrator $1."
# One-off container without a TTY, so the password can be piped in. docker-compose.prod.yml sets the production environment.
dc run --rm --no-deps -T web "${ARGS[@]}" || {
    code=$?
    echo "Failed to create admin user (exit code: $code)" >&2
    exit "$code"
}
echo 'Admin user created successfully!'
