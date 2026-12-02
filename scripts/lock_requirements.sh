#!/usr/bin/env bash
# Resolve dependencies on the same Python/Linux platform used by the app images.
set -euo pipefail
project_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
upgrade=0
case "${1:-}" in
  "") ;;
  --upgrade) upgrade=1 ;;
  --help|-h)
    echo "Usage: $0 [--upgrade]"
    echo "Regenerate hashed locks, retaining existing pins where constraints permit."
    echo "Use --upgrade for an intentional dependency upgrade."
    exit 0 ;;
  *) echo "Usage: $0 [--upgrade]" >&2; exit 2 ;;
esac
[ "$#" -le 1 ] || { echo "Usage: $0 [--upgrade]" >&2; exit 2; }

# Resolve the application and Ansible locks together. Copy back only after all
# five compile successfully. Host copies also avoid creating
# root-owned repository files when Docker runs as root on Linux.
lock_dir=$(mktemp -d "${TMPDIR:-/tmp}/bmh-locks.XXXXXX")
trap 'rm -rf "$lock_dir"' EXIT
mkdir -p "$lock_dir/requirements" "$lock_dir/infra/ansible"
for target in base dev prod; do
  cp "$project_root/requirements/$target.in" "$lock_dir/requirements/"
  if [ -f "$project_root/requirements/$target.txt" ]; then
    cp "$project_root/requirements/$target.txt" "$lock_dir/requirements/"
  fi
done
for name in requirements lint; do
  cp "$project_root/infra/ansible/$name.in" "$lock_dir/infra/ansible/"
  if [ -f "$project_root/infra/ansible/$name.txt" ]; then
    cp "$project_root/infra/ansible/$name.txt" "$lock_dir/infra/ansible/"
  fi
done

set -a
source "$project_root/versions.env"
set +a

# The application locks resolve on the application's Python. The Ansible locks resolve on the infrastructure tooling's Python
# (INFRA_PYTHON_VERSION), the one CI installs for Ansible, and use the application's base lock as a constraint.
docker run --rm \
  --mount "type=bind,source=${lock_dir},target=/workspace" \
  --workdir /workspace \
  --env "LOCK_UPGRADE=$upgrade" \
  "python:$PYTHON_VERSION" sh -c '
    set -e
    pip install --no-cache-dir pip==25.2 pip-tools==7.5.2
    set --
    if [ "$LOCK_UPGRADE" = 1 ]; then set -- --upgrade; fi
    cd requirements
    CUSTOM_COMPILE_COMMAND="scripts/lock_requirements.sh" pip-compile "$@" --generate-hashes --no-emit-index-url --index-url https://pypi.org/simple -o base.txt base.in
    CUSTOM_COMPILE_COMMAND="scripts/lock_requirements.sh" pip-compile "$@" --generate-hashes --no-emit-index-url --index-url https://pypi.org/simple -c base.txt -o dev.txt dev.in
    CUSTOM_COMPILE_COMMAND="scripts/lock_requirements.sh" pip-compile "$@" --generate-hashes --no-emit-index-url --index-url https://pypi.org/simple -c base.txt -o prod.txt prod.in
  '
docker run --rm \
  --mount "type=bind,source=${lock_dir},target=/workspace" \
  --workdir /workspace \
  --env "LOCK_UPGRADE=$upgrade" \
  "python:$INFRA_PYTHON_VERSION" sh -c '
    set -e
    pip install --no-cache-dir pip==25.2 pip-tools==7.5.2
    set --
    if [ "$LOCK_UPGRADE" = 1 ]; then set -- --upgrade; fi
    cd infra/ansible
    CUSTOM_COMPILE_COMMAND="scripts/lock_requirements.sh" pip-compile "$@" --generate-hashes --no-emit-index-url --index-url https://pypi.org/simple -o requirements.txt requirements.in
    CUSTOM_COMPILE_COMMAND="scripts/lock_requirements.sh" pip-compile "$@" --generate-hashes --no-emit-index-url --index-url https://pypi.org/simple -o lint.txt lint.in
  '
# Require every expected result before replacing any existing lock.
for lock in requirements/base.txt requirements/dev.txt requirements/prod.txt infra/ansible/requirements.txt infra/ansible/lint.txt; do
  test -s "$lock_dir/$lock"
done
for target in base dev prod; do
  cp "$lock_dir/requirements/$target.txt" "$project_root/requirements/$target.txt"
done
cp "$lock_dir/infra/ansible/requirements.txt" "$project_root/infra/ansible/requirements.txt"
cp "$lock_dir/infra/ansible/lint.txt" "$project_root/infra/ansible/lint.txt"
echo 'Updated base, dev, prod, Ansible and Ansible lint locks. Review their diff and test before deploying.'
