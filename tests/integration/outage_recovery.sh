#!/usr/bin/env bash
# Pause Redis and then the database of the running test stack: the app's /health must answer 503 while a dependency
# is paused and 200 again once it is back. Run from the repository root with the same environment as `docker compose`.
set -euo pipefail

# A failed check must not leave a service paused, or the stack logs cannot be collected afterwards.
trap 'docker compose unpause db redis 2>/dev/null || true' EXIT

for service in redis db; do
  docker compose pause "$service"
  docker compose exec -T web python /test-support/assert_health.py 503
  docker compose unpause "$service"
  docker compose exec -T web python /test-support/assert_health.py 200
done
