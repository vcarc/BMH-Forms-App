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

# A resolver failure must not leave base/dev/prod locks out of sync. Copy back
# only after all three compile successfully. Host copies also avoid creating
# root-owned repository files when Docker runs as root on Linux.
lock_dir=$(mktemp -d "${TMPDIR:-/tmp}/bmh-locks.XXXXXX")
trap 'rm -rf "$lock_dir"' EXIT
for target in base dev prod; do
  cp "$project_root/requirements/$target.in" "$lock_dir/"
  if [ -f "$project_root/requirements/$target.txt" ]; then
    cp "$project_root/requirements/$target.txt" "$lock_dir/"
  fi
done
compile_command='./scripts/lock_requirements.sh'
if [ "$upgrade" = 1 ]; then compile_command+=' --upgrade'; fi

docker run --rm \
  --mount "type=bind,source=${lock_dir},target=/requirements" \
  --workdir /requirements \
  --env "LOCK_UPGRADE=$upgrade" \
  --env "CUSTOM_COMPILE_COMMAND=$compile_command" \
  python:3.12-slim-bookworm sh -c '
    set -e
    pip install --no-cache-dir pip==25.2 pip-tools==7.5.2
    set --
    if [ "$LOCK_UPGRADE" = 1 ]; then set -- --upgrade; fi
    pip-compile "$@" --generate-hashes --no-emit-index-url --index-url https://pypi.org/simple -o base.txt base.in
    pip-compile "$@" --generate-hashes --no-emit-index-url --index-url https://pypi.org/simple -c base.txt -o dev.txt dev.in
    pip-compile "$@" --generate-hashes --no-emit-index-url --index-url https://pypi.org/simple -c base.txt -o prod.txt prod.in
  '
for target in base dev prod; do
  cp "$lock_dir/$target.txt" "$project_root/requirements/$target.txt"
done
echo 'Updated base, dev and prod locks. Review their diff and test before deploying.'
