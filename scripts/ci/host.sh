#!/usr/bin/env bash
# Server steps of the infrastructure workflow: find the host Terraform created,
# reach it through temporary runner access, and configure it with Ansible.
# Run after scripts/ci/terraform.sh prepare and `terraform init` (the infra-setup action does both).
#
# Reads:  ENVIRONMENT, TF_DIR, AWS_ACCOUNT_ID (the state bucket and its region come from the backend block in versions.tf)
# Writes: HOST_ACTIVE, HOST_INSTANCE and HOST_REGION to GITHUB_ENV (and active/instance/region as step outputs),
#         $RUNNER_TEMP/{infra-outputs,host,configuration}.json
set -euo pipefail
umask 077

fail() { printf '%s\n' "$*" >&2; exit 1; }

# Read a setting of the committed S3 backend block in the environment's versions.tf.
backend_setting() { sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*\"\(.*\)\"[[:space:]]*\$/\1/p" "${TF_DIR:?}/versions.tf" | head -n 1; }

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
    jq --arg bucket "$(backend_setting bucket)" --arg region "$(backend_setting region)" \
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
  [ "${HOST_ACTIVE:-}" = true ] || fail "There is no active $ENVIRONMENT host. Run the workflow with apply first."
}

install_tools() {
  python3 -m venv "$RUNNER_TEMP/infra-configure"
  "$RUNNER_TEMP/infra-configure/bin/pip" install --quiet --require-hashes -r requirements/base.txt
  "$RUNNER_TEMP/infra-configure/bin/pip" install --quiet --require-hashes -r infra/ansible/requirements.txt
  printf '%s\n' "$RUNNER_TEMP/infra-configure/bin" >> "$GITHUB_PATH"
}

# Run a command on the host through temporary, audited runner access.
runner_access() {
  local timeout="$1"; shift
  python scripts/runner_access.py --environment "$ENVIRONMENT" --instance "${HOST_INSTANCE:?}" \
    --region "${HOST_REGION:?}" --timeout "$timeout" -- "$@"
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
  local inventory=infra/ansible/inventory.example.yml
  [ "$ENVIRONMENT" != prod ] || inventory=infra/ansible/inventory.prod.yml
  runner_access 1200 ansible-playbook -i "$inventory" infra/ansible/configure.yml \
    --extra-vars "@$RUNNER_TEMP/configuration.json"
}

command="${1:-}"
case "$command" in
  host_info|require_active|install_tools|wait_for_host|setup_credentials|run_ansible) ;;
  *) fail "Unknown command: $command" ;;
esac
shift
"$command" "$@"
