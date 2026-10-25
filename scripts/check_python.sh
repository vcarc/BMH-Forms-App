#!/usr/bin/env bash
# Shared Python and host checks for CI and the complete local verifier.
set -euo pipefail
[ "$#" -eq 1 ] || { echo "Usage: $0 OUTPUT_DIRECTORY" >&2; exit 2; }
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
mkdir -p "$1"
artifacts=$(cd "$1" && pwd)
cd "$root"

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
