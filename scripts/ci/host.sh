#!/usr/bin/env bash
# Server steps of the infrastructure and CD workflows: find the host Terraform created,
# reach it through temporary runner access, configure it with Ansible, and deploy a release to it.
# Run after scripts/ci/terraform.sh prepare and `terraform init` (the infra-setup action does both).
#
# Reads:  ENVIRONMENT, TF_DIR, AWS_ACCOUNT_ID, AWS_REGION (the state bucket is bmh-terraform-state-<account>-<region>)
#         deploy commands also: REVISION, GITHUB_REPOSITORY, MIGRATION_MODE (maintenance or compatible-migrations),
#         GHCR_USERNAME and GHCR_TOKEN (registry sign-in, also used on the host)
# Writes: HOST_ACTIVE, HOST_INSTANCE and HOST_REGION to GITHUB_ENV (and active/instance/region as step outputs),
#         $RUNNER_TEMP/{infra-outputs,host,configuration}.json
set -euo pipefail
umask 077

fail() { printf '%s\n' "$*" >&2; exit 1; }

# The shared state bucket (also the certificate cache) is named from the account and region; the layout test checks it against each backend block.
state_bucket() { printf 'bmh-terraform-state-%s-%s' "${AWS_ACCOUNT_ID:?}" "${AWS_REGION:?}"; }

host_info() {
  terraform -chdir="${TF_DIR:?}" output -json > "$RUNNER_TEMP/infra-outputs.json"
  local active instance='' region=''
  # An environment that was never applied has no outputs at all: treat it as having no host.
  active=$(jq -er '.instance_enabled.value as $enabled | if . == {} then "false" elif $enabled == true or $enabled == false then ($enabled | tostring) else error("Invalid instance_enabled output") end' "$RUNNER_TEMP/infra-outputs.json")
  if [ "$active" = true ]; then
    jq -e --arg environment "$ENVIRONMENT" --arg account "${AWS_ACCOUNT_ID:?}" '
      .host_configuration.value.bmh_environment == $environment and
      .host_configuration.value.bmh_account_id == $account
    ' "$RUNNER_TEMP/infra-outputs.json" >/dev/null || fail "Terraform host outputs do not match the configured $ENVIRONMENT environment."
    jq '.host_configuration.value' "$RUNNER_TEMP/infra-outputs.json" > "$RUNNER_TEMP/host.json"
    jq --arg bucket "$(state_bucket)" --arg region "$AWS_REGION" \
      --arg domain "$(jq -r '.domain.value | rtrimstr(".")' "$RUNNER_TEMP/infra-outputs.json")" \
      '. + {bmh_certificate_bucket:$bucket,bmh_certificate_region:$region,bmh_domain:$domain}' \
      "$RUNNER_TEMP/host.json" > "$RUNNER_TEMP/configuration.json"
    instance=$(jq -r .instance_name.value "$RUNNER_TEMP/infra-outputs.json")
    region=$(jq -r .host_configuration.value.bmh_region "$RUNNER_TEMP/infra-outputs.json")
  fi
  printf 'HOST_ACTIVE=%s\nHOST_INSTANCE=%s\nHOST_REGION=%s\n' "$active" "$instance" "$region" >> "$GITHUB_ENV"
  printf 'active=%s\ninstance=%s\nregion=%s\n' "$active" "$instance" "$region" >> "$GITHUB_OUTPUT"
}

require_active() {
  [ "${HOST_ACTIVE:-}" = true ] || fail "There is no active $ENVIRONMENT host. Run Infra - Terraform & Ansible with the action Terraform Apply & Ansible Configure first."
}

# With "browser" the acceptance check's Chromium is installed too.
install_tools() {
  python3 -m venv "$RUNNER_TEMP/infra-configure"
  "$RUNNER_TEMP/infra-configure/bin/pip" install --quiet --require-hashes -r requirements/base.txt
  "$RUNNER_TEMP/infra-configure/bin/pip" install --quiet --require-hashes -r infra/ansible/requirements.txt
  [ "${1:-}" != browser ] || "$RUNNER_TEMP/infra-configure/bin/playwright" install --with-deps chromium
  printf '%s\n' "$RUNNER_TEMP/infra-configure/bin" >> "$GITHUB_PATH"
}

# Run a command on the host through temporary, audited runner access. A leading --https also opens the HTTPS port.
runner_access() {
  local timeout="$1" options=(); shift
  if [ "${1:-}" = --https ]; then options+=(--https); shift; fi
  python scripts/runner_access.py --environment "$ENVIRONMENT" --instance "${HOST_INSTANCE:?}" \
    --region "${HOST_REGION:?}" --timeout "$timeout" ${options[@]+"${options[@]}"} -- "$@"
}

wait_for_host() {
  # shellcheck disable=SC2016 # expanded by the remote shell, not here
  runner_access 600 bash -ec 'for attempt in {1..6}; do if ssh -F "$BMH_SSH_CONFIG" -o ConnectTimeout=15 bmh-target true; then exec ssh -F "$BMH_SSH_CONFIG" bmh-target cloud-init status --wait; fi; sleep 5; done; exit 1'
}

setup_credentials() {
  local options=() backup
  backup=$(jq -r '.backup_user_name.value // empty' "$RUNNER_TEMP/infra-outputs.json")
  [ -z "$backup" ] || options+=(--backup-user "$backup")
  runner_access 600 python scripts/setup_credentials.py --environment "$ENVIRONMENT" --existing-parameters-only \
    --aws-region "$(jq -r .bmh_region "$RUNNER_TEMP/host.json")" \
    --ssm-region "$(jq -r .bmh_ssm_region "$RUNNER_TEMP/host.json")" \
    --account-id "$(jq -r .bmh_account_id "$RUNNER_TEMP/host.json")" \
    --host-user "$(jq -r .host_user_name.value "$RUNNER_TEMP/infra-outputs.json")" "${options[@]}"
}

run_ansible() {
  runner_access 1200 ansible-playbook -i infra/ansible/inventory.example.yml infra/ansible/configure.yml \
    --extra-vars "@$RUNNER_TEMP/configuration.json"
}

# Deploys come only from main: an input revision that is not part of origin/main is refused.
require_main_revision() {
  [[ "${REVISION:-}" =~ ^[0-9a-f]{40}$ ]] || fail 'REVISION must be a full 40-character commit hash.'
  git cat-file -e "$REVISION^{commit}" 2>/dev/null || fail "Revision $REVISION is not in this checkout. Fetch the full history."
  git merge-base --is-ancestor "$REVISION" origin/main ||
    fail "Revision $REVISION is not on main. Deploys are only made from main."
}

# Every SSM parameter the environment needs exists, has the right type and a value, before any container is touched.
# Runs under the apply role. The message lists everything wrong at once; it is also shown as an error annotation.
check_secrets() {
  local report="$RUNNER_TEMP/secrets-check.txt" message
  [ -x "$RUNNER_TEMP/infra-configure/bin/python" ] || fail 'Run install_tools first.'
  if "$RUNNER_TEMP/infra-configure/bin/python" scripts/setup_credentials.py --check-only --complete \
      --environment "$ENVIRONMENT" --configuration "$TF_DIR/terraform.tfvars.json" \
      --ssm-region "$(jq -r .ssm_region "$TF_DIR/terraform.tfvars.json")" --account-id "${AWS_ACCOUNT_ID:?}" 2> "$report"; then
    return
  fi
  cat "$report" >&2
  message=$(sed -e 's/%/%25/g' "$report")
  printf '::error title=%s secrets check failed::%s\n' "$ENVIRONMENT" "${message//$'\n'/%0A}"
  { printf '### %s secrets check failed\n\n```\n' "$ENVIRONMENT"; cat "$report"; printf '```\n'; } >> "$GITHUB_STEP_SUMMARY"
  exit 1
}

# Write the deploy variables: the host configuration plus the commit, the image digests and the migration mode.
prepare_release() {
  case "${MIGRATION_MODE:-}" in maintenance|compatible-migrations) ;; *) fail 'MIGRATION_MODE must be maintenance or compatible-migrations.' ;; esac
  local images image nginx_image min_available_mb=${MIN_AVAILABLE_MB:-}
  if [ -n "$min_available_mb" ]; then
    [ "${ENVIRONMENT:-}" = staging ] || fail 'min_available_mb is for staging only.'
    [[ "$min_available_mb" =~ ^[1-9][0-9]{0,5}$ ]] || fail 'min_available_mb must be a whole number of MiB.'
  fi
  images=$(GHCR_USER="${GHCR_USERNAME:-}" python3 scripts/ci/publish_images.py resolve)
  image=$(sed -n 's/^image=//p' <<< "$images")
  nginx_image=$(sed -n 's/^nginx_image=//p' <<< "$images")
  jq -n --arg mode "$MIGRATION_MODE" --arg revision "$REVISION" --arg image "$image" --arg nginx "$nginx_image" \
    --arg min_mb "$min_available_mb" \
    '{bmh_commit: $revision, bmh_image: $image, bmh_nginx_image: $nginx, bmh_migration_mode: $mode, bmh_min_available_mb: $min_mb}' |
    jq -s '.[0] + .[1]' "$RUNNER_TEMP/configuration.json" - > "$RUNNER_TEMP/release.json"
}

# The cheap safety net before touching the server: the deploy playbook must at least parse.
check_playbook() {
  ansible-playbook --syntax-check -i infra/ansible/inventory.example.yml infra/ansible/deploy.yml
}

deploy_release() {
  runner_access 2700 --https ansible-playbook -i infra/ansible/inventory.example.yml infra/ansible/deploy.yml \
    --extra-vars "@$RUNNER_TEMP/release.json"
}

# Staging only for now: the acceptance script is written for the staging URL and release header.
check_release() {
  runner_access 300 --https python tests/staging/acceptance.py \
    --url "https://$(jq -r .bmh_domain "$RUNNER_TEMP/configuration.json")" --revision "${REVISION:?}"
}

# After a failed deploy: print read-only server facts into the job log, so nobody has to open an SSH session.
# Never fails the job. No compose (it needs the secrets), no inspect, no environment, no credentials, no .env.
diagnose_host() {
  local remote
  # shellcheck disable=SC2016 # expanded by the remote shell, not here
  remote='cd /opt/bmh-forms-app || exit 0
step() { printf "\n--- %s\n" "$*"; }
step date; date -u || true
step uptime; uptime || true
step memory; free -m || true
step disk; df -h / || true
step containers; docker ps -a --format "table {{.Names}}\t{{.Status}}\t{{.Image}}" || true
step container resources; docker stats --no-stream --format "table {{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}" || true
step ".deploy"; ls -la .deploy || true
step "deploy lock"
if [ -d .deploy/lock ]; then
  pid=$(cat .deploy/lock/pid 2>/dev/null || true); echo "lock pid: ${pid:-none}"
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then echo "pid $pid is alive"; else echo "pid is not running"; fi
  echo "retain note: $(cat .deploy/lock/retain 2>/dev/null || echo none)"
else echo "no lock"; fi
step "backup setup"; ls -la .deploy/backup-setup* 2>&1 || true
step "backup services"; systemctl list-units "bmh-backup*" --all --no-pager 2>&1 | head -n 12 || true
true'
  # These logs hold application output and can contain personal data: copy them into the job log for staging only.
  if [ "${ENVIRONMENT:-}" = staging ]; then
    # shellcheck disable=SC2016 # expanded by the remote shell, not here
    remote+='
step "last failed deploy"; tail -n 50 .deploy/last-failed-deploy.log || true
step migrations; tail -n 30 migrations.log || true
step "backup journal"; journalctl -u "bmh-backup*" --no-pager -n 30 2>&1 | tail -n 30 || true
for name in $(docker ps -a --format "{{.Names}}" 2>/dev/null | grep -E "web|nginx" | head -n 4); do
  step "logs $name"; docker logs --tail 30 "$name" 2>&1 || true
done'
  fi
  remote+='
exit 0'
  printf '::group::Server diagnostics for %s\n' "$ENVIRONMENT"
  # shellcheck disable=SC2016 # expanded by the local shell that runner_access starts
  if ! runner_access 180 bash -c 'ssh -F "$BMH_SSH_CONFIG" -o ConnectTimeout=15 "$BMH_SSH_HOST" "$1"' _ "$remote" 2>&1 | sed -n '1,400p'; then
    echo 'Server diagnostics could not be collected (no runner access or the host is unreachable).'
  fi
  printf '::endgroup::\n'
  return 0
}

command="${1:-}"
case "$command" in
  host_info|require_active|install_tools|wait_for_host|setup_credentials|run_ansible) ;;
  require_main_revision|check_secrets|prepare_release|check_playbook|deploy_release|check_release|diagnose_host) ;;
  *) fail "Unknown command: $command" ;;
esac
shift
"$command" "$@"
