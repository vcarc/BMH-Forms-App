#!/usr/bin/env bash
# Compatibility entry point; all updates use the migration-safe deployment flow.
set -euo pipefail
PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"
exec bash "$PROJECT_ROOT/scripts/deploy_production.sh" "$@"
