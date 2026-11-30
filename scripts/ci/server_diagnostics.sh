#!/usr/bin/env bash
# Prints read-only facts about the server to the job log when the deploy or the acceptance check failed.
# Needs ENVIRONMENT and, when there is SSH access, BMH_SSH_CONFIG (set by the ssh-access action); run it from the repository root.
# No compose (it needs the secrets), no inspect, no environment, no credentials, no .env. Application logs can hold personal data, so they are printed only for staging, which holds synthetic data only.
set -euo pipefail

[ -f "${BMH_SSH_CONFIG:-}" ] || { echo "There is no SSH access to collect diagnostics."; exit 0; }
show_logs=false
if [ "${ENVIRONMENT:-}" = staging ]; then show_logs=true; fi
echo "::group::Server diagnostics for $ENVIRONMENT"
ssh -F "$BMH_SSH_CONFIG" bmh-target bash -s -- "$show_logs" 2>&1 <<'REMOTE' | sed -n '1,400p' || echo "Server diagnostics could not be collected."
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
step 'host lock (/run/lock/bmh-forms-app.lock, flock: held by a deploy, a backup, a restore, a certificate publication or the weekly update; a deploy stops at once, the others wait)'
step 'active release and restore marker'; readlink current || true; ls -la releases .deploy/restore-in-progress 2>&1 | head -n 12 || true
if [ ! -e /run/lock/bmh-forms-app.lock ]; then echo 'no lock file'
elif holders=$(fuser /run/lock/bmh-forms-app.lock 2> /dev/null) || holders=$(lsof -t /run/lock/bmh-forms-app.lock 2> /dev/null); then echo "held by pid: $holders"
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
