#!/usr/bin/env bash
# Prints read-only facts about the server to the job log when the deploy or the acceptance check failed.
# Needs ENVIRONMENT and, when there is SSH access, BMH_SSH_CONFIG (set by the ssh-access action); run it from the repository root.
# No compose (it needs the secrets), no inspect, no environment, no credentials, no .env. Application logs can hold personal data, so they are printed only when the release settings say the environment holds
# synthetic data only (bmh_synthetic_data in $RUNNER_TEMP/release.json; false when missing).
set -euo pipefail

[ -f "${BMH_SSH_CONFIG:-}" ] || { echo "There is no SSH access to collect diagnostics."; exit 0; }
synthetic_data=$(jq -r '.bmh_synthetic_data // false' "${RUNNER_TEMP:-/nonexistent}/release.json" 2> /dev/null || echo false)
[ "$synthetic_data" = true ] || synthetic_data=false
echo "::group::Server diagnostics for $ENVIRONMENT"
ssh -F "$BMH_SSH_CONFIG" bmh-target bash -s -- "$synthetic_data" 2>&1 <<'REMOTE' | sed -n '1,400p' || echo "Server diagnostics could not be collected."
cd /opt/bmh-forms-app || exit 0
step() { printf '\n--- %s\n' "$*"; }
step date; date -u || true
step uptime; uptime || true
step memory; free -m || true
step disk; df -h / || true
step containers; docker ps -a --format 'table {{.Names}}\t{{.Status}}\t{{.Image}}' || true
step 'container resources'; docker stats --no-stream --format 'table {{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}' || true
step .deploy; ls -la .deploy || true
# Read-only: fuser/lsof only list the processes holding the file open. Testing it with flock would
# take the lock for a moment and could make a deploy starting right then fail.
step 'deploy and backup lock (.deploy/deploy.lock, flock: held by a deploy or by the daily backup; a deploy stops at once, a backup waits up to 30 minutes)'
if [ ! -e .deploy/deploy.lock ]; then echo 'no lock file'
elif holders=$(fuser .deploy/deploy.lock 2> /dev/null) || holders=$(lsof -t .deploy/deploy.lock 2> /dev/null); then echo "held by pid: $holders"
elif command -v fuser > /dev/null || command -v lsof > /dev/null; then echo 'not held'
else echo 'cannot tell: neither fuser nor lsof is installed'; fi
step 'backup services'; systemctl list-units 'bmh-backup*' --all --no-pager 2>&1 | head -n 12 || true
if [ "$1" = true ]; then
  step 'last failed deploy'; tail -n 50 .deploy/last-failed-deploy.log || true
  step migrations; tail -n 30 .deploy/migrations.log || true
  step 'backup journal'; journalctl -u 'bmh-backup*' --no-pager -n 30 2>&1 | tail -n 30 || true
  for name in $(docker ps -a --format '{{.Names}}' 2> /dev/null | grep -E 'web|nginx' | head -n 4); do
    step "logs $name"; docker logs --tail 30 "$name" 2>&1 || true
  done
fi
exit 0
REMOTE
echo "::endgroup::"
