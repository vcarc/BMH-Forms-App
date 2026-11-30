#!/usr/bin/env bash
# Keeps the server patched and tells the operator when it is not healthy. Run by systemd (see deploy/systemd/bmh-maintenance-*): update as root, check as the deployment user.
#   update  Wednesday 03:30 Sao Paulo: wait for any deploy or backup, install Ubuntu security updates, reboot if one is pending.
#   check   after every boot (and at the end of update): containers healthy, the site answers over HTTPS, the certificate is not about to expire.
# Silent when everything works. A failure sends one email through the alert topic and fails the unit, so it shows in the journal too.
# BMH_REBOOT_FLAG only exists so the tests can point at a fake reboot-required file. Reads .deploy/environment (written by Ansible) for BMH_ENVIRONMENT, BMH_DOMAIN, BMH_ALERT_TOPIC_ARN and BMH_BACKUP_METRIC_REGION.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
set -a
# shellcheck source=/dev/null
. .deploy/environment
set +a
# The alert goes out with the server's own AWS profile (the units point AWS_SHARED_CREDENTIALS_FILE at the deploy user's file).
export AWS_PROFILE="bmh-server-$BMH_ENVIRONMENT" AWS_PAGER=

mode=${1:-}
case "$mode" in update | check) ;; *) echo "Usage: $0 update|check" >&2; exit 2 ;; esac
# Renewal starts 30 days before expiry, so under 21 days left means several attempts have already failed.
minimum_certificate_days=21

alerted=0
# $1 is what went wrong, $2 the email subject. The email also says which server it is and where to look.
alert() {
  alerted=1
  echo "ALERT: $1" >&2
  local message
  message="$1

Server: $BMH_DOMAIN ($BMH_ENVIRONMENT)
Time: $(date -u '+%Y-%m-%d %H:%M UTC')
Details: ssh to the server and run: journalctl -u 'bmh-maintenance-*' --since today"
  aws sns publish --topic-arn "$BMH_ALERT_TOPIC_ARN" --region "$BMH_BACKUP_METRIC_REGION" \
    --subject "BMH $BMH_ENVIRONMENT: $2" --message "$message" > /dev/null \
    || echo "The alert could not be sent." >&2
}

# Any failure that did not send its own alert (a failed apt run, for example) still sends one.
finish() {
  local code=$?
  [ "$code" -eq 0 ] || [ "$alerted" -eq 1 ] || alert "The $mode run stopped with exit code $code." "server $mode failed"
}
trap finish EXIT

# Every container of the stack is running and none is unhealthy.
containers_are_healthy() {
  local service
  for service in web scheduler nginx db redis; do
    [ -n "$(docker ps -q --filter "label=com.docker.compose.service=$service" --filter status=running)" ] || { echo "$service is not running"; return 1; }
  done
  [ -z "$(docker ps -q --filter health=unhealthy)" ] || { echo "a container is unhealthy"; return 1; }
}

site_answers() {
  curl -fsS --max-time 15 -o /dev/null --resolve "$BMH_DOMAIN:443:127.0.0.1" "https://$BMH_DOMAIN/login" \
    || { echo "https://$BMH_DOMAIN/login does not answer"; return 1; }
}

certificate_is_valid() {
  echo | timeout 15 openssl s_client -connect 127.0.0.1:443 -servername "$BMH_DOMAIN" 2> /dev/null \
    | openssl x509 -noout -checkend $((minimum_certificate_days * 86400)) > /dev/null \
    || { echo "the certificate expires in under $minimum_certificate_days days"; return 1; }
}

# The stack may still be starting (after a boot or a Docker upgrade): try for five minutes before reporting.
check() {
  local problem
  for _ in $(seq 1 20); do
    problem=$(containers_are_healthy && site_answers && certificate_is_valid) && return 0
    sleep 15
  done
  alert "The health check still failed after 5 minutes of retries. Problem: $problem" "server health check failed"
  return 1
}

update() {
  # deploy.sh holds this lock for a whole deploy and the backup holds it too: never patch in the middle of either.
  exec 9> .deploy/deploy.lock
  # Say it when waiting, so a quiet wait is not mistaken for a hang.
  if ! flock -n 9; then
    echo "A deploy or backup holds the lock: waiting up to 30 minutes."
    flock -w 1800 9 || { alert "A deploy or backup held the lock for 30 minutes, so the weekly update was skipped." "weekly update skipped"; return 1; }
  fi
  echo "Installing the Ubuntu updates."
  export DEBIAN_FRONTEND=noninteractive
  # A failed update must not hide an unhealthy site or an expiring certificate: the check below runs either way, but nothing reboots.
  local failed=0
  # Docker is not upgraded here: its version is pinned in infra/ansible/configure.yml and changes only through a pull request.
  { apt-get -o DPkg::Lock::Timeout=1800 update -qq && unattended-upgrade; } || failed=$?
  if [ "$failed" -ne 0 ]; then
    alert "The Ubuntu update failed with exit code $failed. The health check still ran." "weekly update failed"
    check || true
    return "$failed"
  fi
  if [ -f "${BMH_REBOOT_FLAG:-/var/run/reboot-required}" ]; then
    echo "A reboot is pending: rebooting. bmh-maintenance-check runs after the boot."
    systemctl reboot
    return 0
  fi
  check
}

"$mode"   # update or check, validated at the top
