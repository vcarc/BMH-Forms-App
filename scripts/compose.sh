#!/usr/bin/env bash
# Docker Compose for the active release, as the deploy scripts run it: this release's Compose file and versions.env, the shared .env and state, the
# project bmh-forms-app. Use it instead of a bare `docker compose` on the server, for example:  scripts/compose.sh ps   scripts/compose.sh logs db
# Run it from the active release (/opt/bmh-forms-app/current/scripts/compose.sh).
set -euo pipefail
# shellcheck source=scripts/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
bmh_locate
bmh_compose_files
cd "$ROOT"
dc "$@"
