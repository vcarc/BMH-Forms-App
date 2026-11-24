#!/usr/bin/env bash
# Runs tests/visual/tailwind_regression.py in the network-less bmh-verify-tools:test image, with the repository read-only and test-artifacts writable.
# Needs Docker and the bmh-verify-tools:test image (docker buildx bake tools); run it from the repository root.
# Every argument is passed on to tailwind_regression.py; write its output below /artifacts (that is test-artifacts on the host).
set -euo pipefail

mkdir -p test-artifacts
docker run --rm --network none -e PYTHONPATH=/workspace -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$PWD:/workspace:ro" -v "$PWD/test-artifacts:/artifacts" -w /workspace bmh-verify-tools:test \
  python tests/visual/tailwind_regression.py "$@"
