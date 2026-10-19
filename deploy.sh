#!/usr/bin/env bash
# Compatibility entry point for the maintained manual deployment script.
set -euo pipefail
PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_ROOT"
exec bash "$PROJECT_ROOT/scripts/deploy_production.sh" "$@"
