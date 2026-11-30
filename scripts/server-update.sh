#!/usr/bin/env bash
# The weekly operating-system update: the only thing on this server that runs as root by design. Ansible installs this file as
# /usr/local/sbin/bmh-server-update (root-owned, so no one who can write to the deployment folder can change what root runs) and the settings it needs
# as /etc/bmh/maintenance.env (BMH_USER, BMH_ROOT); it sources nothing from the release folders and calls nothing in them except as the deployment user.
# Run by systemd (deploy/systemd/bmh-maintenance-update@.service) on Wednesday 03:30 Sao Paulo:
#   1. wait for the host lock (a deploy, backup, restore, certificate publication) and keep it until the host reboots or this script ends;
#   2. install Ubuntu security updates (Docker is pinned and changes only through a pull request);
#   3. tell the operator, as the deployment user, if that failed; run the health and certificate check either way;
#   4. reboot when the updates ask for it and nothing failed. The lock stays held while the host is committed to rebooting, so no deploy starts in between.
# BMH_REBOOT_FLAG and BMH_LOCK_FILE only exist so the tests can point at fake files.
set -euo pipefail

user=${BMH_USER:?BMH_USER is missing: /etc/bmh/maintenance.env}
root=${BMH_ROOT:?BMH_ROOT is missing: /etc/bmh/maintenance.env}
[[ "$user" =~ ^[a-z_][a-z0-9_-]*$ ]] || { echo "Invalid BMH_USER." >&2; exit 1; }
maintenance=$root/current/scripts/server-maintenance.sh

# Everything that reads or runs files of the release runs as the deployment user, never as root.
as_user() { runuser -u "$user" -- "$@"; }
alert() { as_user "$maintenance" alert "$2" "$1" || echo "The alert could not be sent." >&2; }

lock=${BMH_LOCK_FILE:-/run/lock/bmh-forms-app.lock}
exec 9< "$lock"
if ! flock -n 9; then
  echo "A deploy, backup, restore or certificate publication holds the lock: waiting up to 30 minutes."
  flock -w 1800 9 || { alert "A deploy or backup held the lock for 30 minutes, so the weekly update was skipped." "weekly update skipped"; exit 1; }
fi

echo "Installing the Ubuntu updates."
export DEBIAN_FRONTEND=noninteractive
failed=0
{ apt-get -o DPkg::Lock::Timeout=1800 update -qq && unattended-upgrade; } || failed=$?
if [ "$failed" -ne 0 ]; then
  alert "The Ubuntu update failed with exit code $failed. The health check still ran." "weekly update failed"
fi

# A failed update never hides an unhealthy site or an expiring certificate.
checked=0
as_user "$maintenance" check || checked=$?
[ "$failed" -eq 0 ] || exit "$failed"
[ "$checked" -eq 0 ] || exit "$checked"

if [ -f "${BMH_REBOOT_FLAG:-/var/run/reboot-required}" ]; then
  echo "A reboot is pending: rebooting. bmh-maintenance-check runs after the boot."
  systemctl reboot
  # The lock (descriptor 9) is held until the reboot stops this unit, so nothing starts meanwhile. If the reboot does not happen, say so.
  sleep "${BMH_REBOOT_WAIT:-300}"
  alert "The server did not reboot within five minutes after the update asked for it." "weekly reboot did not happen"
  exit 1
fi
