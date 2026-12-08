#!/usr/bin/env bash
# Reset an existing user's password using a one-off container from the active release.
set -euo pipefail
# shellcheck source=scripts/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
bmh_locate

usage() {
    cat >&2 <<'USAGE'
Usage: scripts/reset_password.sh EMAIL [--password-stdin]

  EMAIL             An existing user.
  --password-stdin  Read the password from standard input. Without it you are asked for it twice, hidden.

On the server, interactively:
  /opt/bmh-forms-app/current/scripts/reset_password.sh user@example.com

From standard input (typed once, hidden; never in the shell history or the process list):
  read -rs new_password
  printf '%s\n' "$new_password" | /opt/bmh-forms-app/current/scripts/reset_password.sh user@example.com --password-stdin
  unset new_password
USAGE
    exit 2
}

# Only these arguments. A password on the command line would show in the process list and the shell history.
[ "$#" -eq 1 ] || { [ "$#" -eq 2 ] && [ "$2" = --password-stdin ]; } || usage

cd "$ROOT"
bmh_compose_files
[ -f .env ] || die 'Missing .env: the server is not configured. Run the Configure step first.'
bmh_use_running_web_image

# The prompt needs a terminal; piped input must not have one.
tty=()
if [ "$#" -eq 2 ]; then tty=(-T); fi
dc run --rm --no-deps ${tty[@]+"${tty[@]}"} web flask reset-password --email "$1" "${@:2}"
