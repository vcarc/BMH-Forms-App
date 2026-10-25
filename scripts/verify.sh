#!/usr/bin/env bash
# Local release verification; only uniquely named disposable Docker resources.
set -euo pipefail
usage() { echo "Usage: $0 [--no-build] [--image IMAGE] [--visual-css-sha256 SHA256]"; }
no_build=false
app_image=bmh-verify-web:test
visual_css_sha256=
while [ "$#" -gt 0 ]; do
    case "$1" in
        --help|-h) usage; exit 0 ;;
        --no-build) no_build=true; shift ;;
        --visual-css-sha256)
            [ "$#" -ge 2 ] || { usage >&2; exit 2; }
            visual_css_sha256=$2
            [[ "$visual_css_sha256" =~ ^[0-9a-f]{64}$ ]] || { usage >&2; exit 2; }
            shift 2 ;;
        --image)
            [ "$#" -ge 2 ] || { usage >&2; exit 2; }
            app_image=$2
            [[ "$app_image" =~ ^[a-z0-9][a-zA-Z0-9._/:@-]*$ ]] || { usage >&2; exit 2; }
            shift 2 ;;
        *) usage >&2; exit 2 ;;
    esac
done
# Preserve options when the artifact helper re-executes this script under its lock.
verify_options=(--image "$app_image")
[ -z "$visual_css_sha256" ] || verify_options+=(--visual-css-sha256 "$visual_css_sha256")
[ "$no_build" = false ] || verify_options+=(--no-build)
if [ "$no_build" = false ] && [[ "$app_image" = *@* ]]; then
    echo 'A digest reference requires --no-build; builds need a tag.' >&2
    usage >&2
    exit 2
fi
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
    exec "$verification_python" "$root/tests/support/artifacts.py" --lock "$artifact_lock" bash "$root/scripts/verify.sh" "${verify_options[@]}"
fi
trap '"$verification_python" "$root/tests/support/artifacts.py" --release-lock "$artifact_lock"' EXIT
"$verification_python" "$root/tests/support/artifacts.py" --check-baseline
"$verification_python" "$root/tests/support/artifacts.py" "$artifacts"
export BMH_VERIFICATION_ARTIFACTS="$artifacts"
mkdir -p "$artifacts"
exec > >(tee "$artifacts/verify.log") 2>&1
"$verification_python" "$root/tests/support/artifacts.py" --baseline-state > "$artifacts/baseline-before.json"
revision=$(git rev-parse HEAD)
[[ "$revision" =~ ^[0-9a-f]{40}$ ]] || { echo 'Cannot determine the Git commit.' >&2; exit 1; }
source_status=$(git status --porcelain --untracked-files=normal)
source_clean=true
[ -z "$source_status" ] || source_clean=false
image_id=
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
        final_image=$(docker image inspect --format '{{.Id}}' "$app_image") || result=1
        if [ "${final_image:-}" != "$image_id" ]; then
            echo 'ERROR: the candidate image changed during verification.' >&2
            result=1
        fi
    fi
    if [ "$result" -eq 0 ]; then
        printf '{"image":"%s","image_id":"%s","revision":"%s","source_clean":%s,"visual_css_sha256":"%s"}\n' \
            "$app_image" "$image_id" "$revision" "$source_clean" "$visual_css_sha256" > "$artifacts/verified-image.json"
        printf '\nAll required checks passed. Artifacts: %s\n' "$artifacts"
    fi
    exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if [ "$no_build" = false ]; then
    docker build -f Dockerfile.prod --build-arg "BMH_VERSION=$revision" -t "$app_image" .
    docker build -f nginx/prod/Dockerfile -t bmh-verify-nginx:test .
    docker build -f Dockerfile -t bmh-verify-tools:test .
    docker build -f Dockerfile.prod --target css-builder -t bmh-verify-css:test .
    docker build -f tests/support/ansible/Dockerfile -t bmh-ansible-check:test infra/ansible
fi

# Use the local content ID in every app container, even if a tag changes later.
image_id=$(docker image inspect --format '{{.Id}}' "$app_image")
[[ "$image_id" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo 'Invalid candidate image ID.' >&2; exit 1; }
image_version=$(docker image inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$image_id" | sed -n 's/^STATIC_FILE_VERSION=//p')
image_revision=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image_id")
if [ "$image_version" != "$revision" ] || [ "$image_revision" != "$revision" ]; then
    echo 'Candidate image does not match this Git commit; rebuild it with BMH_VERSION set to the commit ID.' >&2
    exit 1
fi
export BMH_TEST_APP_IMAGE="$image_id"
if [ -n "$visual_css_sha256" ]; then
    actual_css=$(docker run --rm --network none --entrypoint sha256sum "$image_id" /app/app/static/dist/css/output.css)
    if [ "${actual_css%% *}" != "$visual_css_sha256" ]; then
        echo 'Candidate CSS differs from the CSS that passed visual verification.' >&2
        exit 1
    fi
fi

# Script checks launch many Python stand-ins for external commands. Measuring
# application coverage in those processes adds cost without useful app coverage.
infrastructure_tests=(
    tests/unit/test_artifacts.py
    tests/unit/test_backup_database.py
    tests/unit/test_backup_health.py
    tests/unit/test_backup_setup.py
    tests/unit/test_deploy.py
    tests/unit/test_infra_pipeline.py
    tests/unit/test_lock_requirements.py
    tests/unit/test_restore_database.py
    tests/unit/test_runner_access.py
    tests/unit/test_runtime_dependencies.py
    tests/unit/test_setup_credentials.py
    tests/unit/test_startup_scripts.py
    tests/unit/test_verify_script.py
    tests/unit/test_visual_harness.py
)
application_ignores=()
for test_file in "${infrastructure_tests[@]}"; do
    application_ignores+=("--ignore=$test_file")
done

printf '\nRunning infrastructure Python checks without coverage\n'
docker run --rm --network none \
    -e PYTHONDONTWRITEBYTECODE=1 \
    -v "$root:/workspace:ro" -v "$artifacts:/artifacts" -w /workspace \
    bmh-verify-tools:test python -m pytest "${infrastructure_tests[@]}" \
    -p no:cacheprovider -p tests.support.verification_plugin --no-cov \
    --junitxml=/artifacts/infrastructure-python.xml

printf '\nRunning application Python checks with coverage\n'
docker run --rm --network none \
    -e PYTHONDONTWRITEBYTECODE=1 -e COVERAGE_FILE=/artifacts/.coverage \
    -v "$root:/workspace:ro" -v "$artifacts:/artifacts" -w /workspace \
    bmh-verify-tools:test python -m pytest tests/unit tests/integration tests/frontend \
    "${application_ignores[@]}" \
    --ignore=tests/unit/test_ansible_host.py \
    --ignore=tests/integration/database/test_mysql_transactions.py \
    --ignore=tests/integration/database/test_initialization.py \
    --ignore=tests/integration/database/test_backup_restore.py \
    --ignore=tests/integration/infrastructure/test_redis_backend.py \
    --ignore=tests/integration/infrastructure/test_compose_startup.py \
    --ignore=tests/integration/infrastructure/test_container_runtime.py \
    --ignore=tests/integration/infrastructure/test_deployment_rehearsal.py \
    --ignore=tests/integration/infrastructure/test_pdf_runtime.py \
    -p no:cacheprovider -p tests.support.verification_plugin \
    --cov=app --cov-branch --cov-report=json:/artifacts/coverage.json \
    --junitxml=/artifacts/python.xml

printf '\nChecking host configuration and release tasks\n'
docker run --rm --network none --memory 768m --cpus 1 \
    --tmpfs /var/tmp:rw,size=128m -e PYTHONDONTWRITEBYTECODE=1 \
    -v "$root:/workspace:ro" bmh-ansible-check:test \
    sh -c 'ansible-playbook -i infra/ansible/inventory.example.yml infra/ansible/host.yml --syntax-check && python -m unittest discover -s tests/unit -p test_ansible_host.py -v'

printf '\nChecking PDF rendering/permissions and visual comparator\n'
docker run --rm --network none -e BMH_TEST_PDF_RUNTIME=1 \
    -e BMH_PDF_ARTIFACTS=/artifacts/pdf \
    -v "$root:/workspace:ro" -v "$artifacts:/artifacts" -w /workspace bmh-verify-tools:test \
    python -m unittest tests.integration.infrastructure.test_pdf_runtime tests.visual.check_comparator -v

if [ -z "$visual_css_sha256" ]; then
    printf '\nComparing UI with the reviewed Git design\n'
    docker run --rm --network none -e PYTHONPATH=/workspace \
        -v "$root:/workspace:ro" -v "$artifacts:/artifacts" -w /workspace \
        bmh-verify-tools:test python tests/visual/tailwind_regression.py \
        --output /artifacts/visual --css /app/app/static/dist/css/output.css \
        --baseline tests/visual/baseline --extra-states
fi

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
    tests/integration/infrastructure/test_redis_backend.py -p no:cacheprovider -p tests.support.verification_plugin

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
BMH_TEST_COMPOSE_CONFIG=1 "$verification_python" -m unittest tests.integration.infrastructure.test_compose_startup -v
BMH_TEST_CONTAINER_RUNTIME=1 BMH_RUNTIME_WEB_IMAGE="$image_id" \
    BMH_RUNTIME_NGINX_IMAGE=bmh-verify-nginx:test \
    "$verification_python" -m unittest tests.integration.infrastructure.test_container_runtime -v
# Free the main test stack before the restore check starts its own MySQL.
# Save logs first; the EXIT trap still retries cleanup if teardown fails.
"${compose[@]}" logs --no-color > "$artifacts/stack.log" 2>&1
"${compose[@]}" down --volumes --remove-orphans
printf '\nChecking backup restoration in disposable MySQL\n'
BMH_TEST_BACKUP_RESTORE=1 "$verification_python" -m unittest tests.integration.database.test_backup_restore -v

# Explicit opt-in: exercise the real deploy script with isolated production
# services and a test-only secret provider. No staging/AWS acceptance is implied.
if [ "${BMH_TEST_DEPLOYMENT_REHEARSAL:-}" = 1 ]; then
    BMH_REHEARSAL_WEB_IMAGE="$app_image" BMH_REHEARSAL_NGINX_IMAGE=bmh-verify-nginx:test \
        "$verification_python" -m unittest tests.integration.infrastructure.test_deployment_rehearsal -v
fi
