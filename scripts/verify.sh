#!/usr/bin/env bash
# Local release verification; only uniquely named disposable Docker resources.
set -euo pipefail
case "${1:-}" in
    ""|--no-build) ;;
    --help|-h) echo "Usage: $0 [--no-build]"; exit 0 ;;
    *) echo "Usage: $0 [--no-build]" >&2; exit 2 ;;
esac
[ "$#" -le 1 ] || { echo "Usage: $0 [--no-build]" >&2; exit 2; }
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$root"
# Desktop PATHs may contain an incompatible interpreter (e.g. Intel Python on
# Apple Silicon). Probe it before doing any work, then try the system runtime.
verification_python=""
for candidate in "${BMH_HOST_PYTHON:-python3}" /usr/bin/python3; do
    if "$candidate" -c 'import sys; assert sys.version_info >= (3, 8)' >/dev/null 2>&1; then
        verification_python="$candidate"
        break
    fi
done
if [[ -z "$verification_python" ]]; then
    printf 'A working host Python 3.8+ is required for Docker runtime checks.\n' >&2
    exit 1
fi
project="bmh-verify-$(date +%s)-$$"
artifacts="$root/test-artifacts/verification"
mkdir -p "$root/test-artifacts"
# An inherited OS lock survives children and releases even after SIGKILL.
artifact_lock="$root/test-artifacts/.verification-lock"
if [[ "${BMH_VERIFICATION_LOCK_PID:-}" != "$$" ]]; then
    exec "$verification_python" "$root/tests/support/artifacts.py" --lock "$artifact_lock" bash "$root/scripts/verify.sh" "$@"
fi
trap '"$verification_python" "$root/tests/support/artifacts.py" --release-lock "$artifact_lock"' EXIT
"$verification_python" "$root/tests/support/artifacts.py" --check-baseline
"$verification_python" "$root/tests/support/artifacts.py" "$artifacts"
export BMH_VERIFICATION_ARTIFACTS="$artifacts"
mkdir -p "$artifacts"
exec > >(tee "$artifacts/verify.log") 2>&1
"$verification_python" "$root/tests/support/artifacts.py" --baseline-state > "$artifacts/baseline-before.json"
compose=(docker compose --env-file /dev/null --project-name "$project" -f docker-compose.test.yml)
cleanup() {
    result=$?
    trap - EXIT INT TERM
    "${compose[@]}" unpause db redis >/dev/null 2>&1 || true
    if [ ! -f "$artifacts/stack.log" ]; then
        "${compose[@]}" logs --no-color > "$artifacts/stack.log" 2>&1 || true
    fi
    if ! "${compose[@]}" down --volumes --remove-orphans > "$artifacts/cleanup.log" 2>&1; then
        echo "WARNING: test stack cleanup failed; inspect $artifacts/cleanup.log and project $project." >&2
        if [ "$result" -eq 0 ]; then result=1; fi
    fi
    "$verification_python" "$root/tests/support/artifacts.py" --baseline-state > "$artifacts/baseline-after.json"
    if ! cmp -s "$artifacts/baseline-before.json" "$artifacts/baseline-after.json"; then
        echo "ERROR: baseline files or Git status changed; inspect baseline-before.json and baseline-after.json." >&2
        if [ "$result" -eq 0 ]; then result=1; fi
    fi
    "$verification_python" "$root/tests/support/artifacts.py" --release-lock "$artifact_lock"
    if [ "$result" -eq 0 ]; then
        printf '\nAll required checks passed. Artifacts: %s\n' "$artifacts"
    fi
    exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if [[ "${1:-}" != "--no-build" ]]; then
    docker build -f Dockerfile.prod -t bmh-verify-web:test .
    docker build -f nginx/prod/Dockerfile -t bmh-verify-nginx:test .
    docker build -f Dockerfile -t bmh-verify-tools:test .
    docker build -f Dockerfile.prod --target css-builder -t bmh-verify-css:test .
fi

printf '\nRunning isolated Python checks\n'
docker run --rm --network none \
    -e PYTHONDONTWRITEBYTECODE=1 -e COVERAGE_FILE=/artifacts/.coverage \
    -v "$root:/workspace:ro" -v "$artifacts:/artifacts" -w /workspace \
    bmh-verify-tools:test python -m pytest tests/unit tests/integration tests/frontend \
    --ignore=tests/integration/database/test_mysql_transactions.py \
    --ignore=tests/integration/database/test_initialization.py \
    --ignore=tests/integration/database/test_backup_restore.py \
    --ignore=tests/integration/test_redis_backend.py \
    --ignore=tests/integration/test_compose_startup.py \
    --ignore=tests/integration/test_container_runtime.py \
    --ignore=tests/integration/test_deployment_rehearsal.py \
    --ignore=tests/integration/test_pdf_runtime.py \
    -p no:cacheprovider -p tests.support.verification_plugin \
    --cov=app --cov-branch --cov-report=json:/artifacts/coverage.json \
    --junitxml=/artifacts/python.xml

printf '\nChecking PDF rendering/permissions and visual comparator\n'
docker run --rm --network none -e BMH_TEST_PDF_RUNTIME=1 \
    -e BMH_PDF_ARTIFACTS=/artifacts/pdf \
    -v "$root:/workspace:ro" -v "$artifacts:/artifacts" -w /workspace bmh-verify-tools:test \
    python -m unittest tests.integration.test_pdf_runtime tests.visual.check_comparator -v

printf '\nComparing UI with the reviewed Git design\n'
docker run --rm --network none -e PYTHONPATH=/workspace \
    -v "$root:/workspace:ro" -v "$artifacts:/artifacts" -w /workspace \
    bmh-verify-tools:test python tests/visual/tailwind_regression.py \
    --output /artifacts/visual --css /app/app/static/dist/css/output.css \
    --baseline tests/visual/baseline --extra-states

printf '\nRunning frontend checks on Node 24\n'
docker run --rm --network none -v "$root/tests/frontend:/build/tests/frontend:ro" bmh-verify-css:test npm run test:css
docker run --rm --network none -v "$root/tests/frontend:/build/tests/frontend:ro" bmh-verify-css:test npm run test:js

printf '\nStarting disposable production-like stack\n'
"${compose[@]}" up -d --wait --wait-timeout 180 db redis mail web nginx

# The existing MySQL transaction cases use a separate, fixed synthetic schema.
"${compose[@]}" exec -T db mysql -uroot -psynthetic-test-root -e \
    "CREATE DATABASE bmh_transaction_test; GRANT ALL ON bmh_transaction_test.* TO 'bmh_test'@'%'; CREATE DATABASE bmh_migration_test; GRANT ALL ON bmh_migration_test.* TO 'bmh_test'@'%';"
db_id=$("${compose[@]}" ps -q db)
redis_id=$("${compose[@]}" ps -q redis)
docker run --rm --network "container:$db_id" -e BMH_TEST_MYSQL_PORT=3306 \
    -v "$root:/workspace:ro" -w /workspace bmh-verify-tools:test python -m pytest \
    tests/integration/database/test_mysql_transactions.py tests/integration/database/test_initialization.py -p no:cacheprovider -p tests.support.verification_plugin
docker run --rm --network "container:$redis_id" -e BMH_TEST_REDIS_PORT=6379 \
    -v "$root:/workspace:ro" -w /workspace bmh-verify-tools:test python -m pytest \
    tests/integration/test_redis_backend.py -p no:cacheprovider -p tests.support.verification_plugin

printf '\nChecking SMTP certificate validation and timeouts\n'
"${compose[@]}" exec -T web python /test-support/assert_smtp_transport.py

printf '\nRunning browser journeys\n'
"${compose[@]}" run --rm --no-deps browser

printf '\nChecking dependency outage and recovery\n'
for service in redis db; do
    "${compose[@]}" pause "$service"
    "${compose[@]}" exec -T web python /test-support/assert_health.py 503
    "${compose[@]}" unpause "$service"
    "${compose[@]}" exec -T web python /test-support/assert_health.py 200
done

printf '\nChecking proxy/certificate reload and shutdown\n'
BMH_TEST_COMPOSE_CONFIG=1 "$verification_python" -m unittest tests.integration.test_compose_startup -v
BMH_TEST_CONTAINER_RUNTIME=1 BMH_RUNTIME_WEB_IMAGE=bmh-verify-web:test \
    BMH_RUNTIME_NGINX_IMAGE=bmh-verify-nginx:test \
    "$verification_python" -m unittest tests.integration.test_container_runtime -v
# Free the main test stack before the restore check starts its own MySQL.
# Save logs first; the EXIT trap still retries cleanup if teardown fails.
"${compose[@]}" logs --no-color > "$artifacts/stack.log" 2>&1
"${compose[@]}" down --volumes --remove-orphans
printf '\nChecking backup restoration in disposable MySQL\n'
BMH_TEST_BACKUP_RESTORE=1 "$verification_python" -m unittest tests.integration.database.test_backup_restore -v

# Explicit opt-in: exercise the real deploy script with isolated production
# services and a test-only secret provider. No staging/AWS acceptance is implied.
if [ "${BMH_TEST_DEPLOYMENT_REHEARSAL:-}" = 1 ]; then
    BMH_REHEARSAL_WEB_IMAGE=bmh-verify-web:test BMH_REHEARSAL_NGINX_IMAGE=bmh-verify-nginx:test \
        "$verification_python" -m unittest tests.integration.test_deployment_rehearsal -v
fi
