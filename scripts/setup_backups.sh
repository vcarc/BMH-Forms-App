#!/usr/bin/env bash
# Commission or refresh host backup scheduling without deploying the application.
set -euo pipefail
case "${1:-}" in
    "") ;;
    --help|-h)
        echo "Usage: $0"
        echo "First run commissions daily backups and monitoring; later runs refresh units."
        exit 0
        ;;
    *) echo "Usage: $0" >&2; exit 2 ;;
esac
[ "$#" -eq 0 ] || { echo "Usage: $0" >&2; exit 2; }
PROJECT_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$PROJECT_ROOT"
source "$PROJECT_ROOT/scripts/lib/production.sh"
setup_production_backups
