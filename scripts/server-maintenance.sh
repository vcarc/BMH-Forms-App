#!/usr/bin/env bash
# Tells the operator when the server is not healthy. Run as the deployment user (never root) from the active release by systemd (deploy/systemd/bmh-maintenance-*,
# bmh-certificate-alert@) and by scripts/server-update.sh, which runs as root and drops to this user for everything below.
#   check                    after every boot and after the weekly update: containers healthy, the site answers over HTTPS, the certificate is not about to expire.
#   alert SUBJECT MESSAGE    send one alert email (used for a failed update and a failed certificate renewal).
# Silent when everything works. A failure sends one email through the alert topic and fails the unit, so it shows in the journal too.
# Reads .deploy/environment (written by Ansible) for BMH_ENVIRONMENT, BMH_DOMAIN, BMH_ALERT_TOPIC_ARN and BMH_BACKUP_METRIC_REGION.
set -euo pipefail
# shellcheck source=scripts/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
bmh_locate
set -a
# shellcheck source=/dev/null
. "$STATE/environment"
set +a
# The alert goes out with the server's own AWS profile (the units point AWS_SHARED_CREDENTIALS_FILE at the deploy user's file).
export AWS_PROFILE="bmh-server-$BMH_ENVIRONMENT" AWS_PAGER=

mode=${1:-}
case "$mode" in check | alert) ;; *) echo "Usage: $0 check | alert SUBJECT MESSAGE" >&2; exit 2 ;; esac
# Renewal starts when a third of the certificate's life is left: 30 days for one of 90 days, 15 for one of 45 (Let's Encrypt from 2028). It is tried twice a day
# and has its own alert when it fails, so under 10 days left means it kept failing, or did not run at all.
minimum_certificate_days=10

alerted=0
# $1 is what went wrong, $2 the email subject. The email also says which server it is and where to look.
alert() {
  alerted=1
  echo "ALERT: $1" >&2
  local message
  message="$1

Server: $BMH_DOMAIN ($BMH_ENVIRONMENT)
Time: $(date -u '+%Y-%m-%d %H:%M UTC')
Details: ssh to the server and run: journalctl -u 'bmh-*' --since today"
  aws sns publish --topic-arn "$BMH_ALERT_TOPIC_ARN" --region "$BMH_BACKUP_METRIC_REGION" \
    --subject "BMH $BMH_ENVIRONMENT: $2" --message "$message" > /dev/null \
    || echo "The alert could not be sent." >&2
}

# Any failure that did not send its own alert still sends one.
finish() {
  local code=$?
  [ "$code" -eq 0 ] || [ "$alerted" -eq 1 ] || alert "The $mode run stopped with exit code $code." "server $mode failed"
}
trap finish EXIT

# Every container of the stack is running and none is unhealthy.
containers_are_healthy() {
  local service project unhealthy
  project=$(bmh_project)
  for service in web scheduler nginx db redis; do
    [ -n "$(docker ps -q --filter "label=com.docker.compose.project=$project" \
      --filter "label=com.docker.compose.service=$service" --filter status=running)" ] || { echo "$service is not running"; return 1; }
  done
  unhealthy=$(docker ps -q --filter "label=com.docker.compose.project=$project" --filter health=unhealthy) || { echo "the containers could not be listed"; return 1; }
  [ -z "$unhealthy" ] || { echo "a container is unhealthy"; return 1; }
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

case "$mode" in
  check) check ;;
  alert)
    [ "$#" -eq 3 ] || { echo "Usage: $0 alert SUBJECT MESSAGE" >&2; exit 2; }
    alert "$3" "$2"
    ;;
esac
