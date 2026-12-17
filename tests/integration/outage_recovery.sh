#!/usr/bin/env bash
# Pause Redis and then the database of the running test stack: the app's /health must answer 503 while a dependency
# is paused and 200 again once it is back. Run from the repository root with the same environment as `docker compose`.
set -euo pipefail

# A failed check must not leave a service paused, or the stack logs cannot be collected afterwards.
trap 'docker compose unpause db redis 2>/dev/null || true' EXIT

# The browser tests bring Gunicorn's workers close to max_requests. A worker replaced while MySQL is paused cannot start, and this stack has no restart policy:
# new workers keep these checks about /health alone. That replacement, and the recovery from it, is tested on the production stack by
# test_deployment_rehearsal.py (the_application_recovers_by_itself_from_a_database_outage).
docker compose up -d --no-deps --force-recreate --wait web

for service in redis db; do
  docker compose pause "$service"
  docker compose exec -T web python /test-support/assert_health.py 503
  docker compose unpause "$service"
  docker compose exec -T web python /test-support/assert_health.py 200
done

# Recreate the application on the same database, as a deployment does: the security settings an administrator saved
# during the browser tests are read again, login works for an administrator and a professional, and the row is unchanged.
settings() {
  docker compose exec -T -e MYSQL_PWD=synthetic-test-user db \
    mysql -ubmh_test -N bmh_db -e "SELECT setting_value FROM security_settings WHERE setting_key = 'rate_limit_login'"
}
before=$(settings)
test -n "$before"
docker compose up -d --no-deps --force-recreate --wait web
docker compose exec -T web python /test-support/assert_health.py 200
# Nginx resolves the application's address when it loads its configuration.
docker compose exec -T nginx nginx -s reload
docker compose run --rm --no-deps browser python -m pytest -q -p no:cacheprovider --timeout=180 \
  tests/browser/test_form_validation.py -k test_security_settings
test "$(settings)" = "$before"
