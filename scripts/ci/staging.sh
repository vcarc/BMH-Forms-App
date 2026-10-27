#!/usr/bin/env bash
# Shared staging configuration for the infrastructure and application workflows.
# Authentication, Terraform init/plan/apply and Ansible stay in the workflows.
set -euo pipefail
umask 077

prepare_terraform_backend() {
    jq -e --arg role "$AWS_ROLE" '
      .manage_environment == true and (.aws_account_id | test("^[0-9]{12}$")) and
      $role == ("arn:aws:iam::" + .aws_account_id + ":role/bmh-github-staging") and
      .host_user_name == "bmh-app-staging" and
      (.secret_values // {} | length == 0) and (.secret_versions // {} | length == 0) and
      .dns_record.name != null and .dns_record.name == .app_parameters.domain
    ' <<< "$STAGING_TFVARS" > /dev/null
    [[ "$TF_STATE_BUCKET" =~ ^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$ ]]
    printf '%s\n' "$STAGING_TFVARS" | jq -S . > "$RUNNER_TEMP/staging-inputs.json"
    cp "$RUNNER_TEMP/staging-inputs.json" "$TF_DIR/terraform.tfvars.json"
    jq -nr --arg bucket "$TF_STATE_BUCKET" --arg region "$TF_STATE_REGION" \
      --arg account "$(jq -r .aws_account_id <<< "$STAGING_TFVARS")" '
      "bucket = " + ($bucket | tojson), "key = \"bmh/staging/terraform.tfstate\"",
      "region = " + ($region | tojson), "encrypt = true", "use_lockfile = true",
      "allowed_account_ids = [" + ($account | tojson) + "]"
    ' > "$TF_DIR/backend.hcl"
}

validate_staging_instance() {
    terraform -chdir="$TF_DIR" output -json > "$RUNNER_TEMP/staging-outputs.json"
    active=$(jq -r '(.instance_enabled.value // false) as $active |
      if $active == true or $active == false then $active
      else error("Invalid staging lifecycle output") end' "$RUNNER_TEMP/staging-outputs.json")
    if [ "$active" = false ]; then
      echo 'active=false' >> "$GITHUB_OUTPUT"
      echo 'Staging is inactive.'
      exit 0
    fi
    jq -e --argjson expected "$STAGING_TFVARS" '
      .host_configuration.value.bmh_environment == "staging" and
      .host_configuration.value.bmh_account_id == $expected.aws_account_id and
      .instance_name.value == $expected.instance_name and
      (.domain.value | rtrimstr(".")) == ($expected.app_parameters.domain | rtrimstr(".")) and
      .host_configuration.value.bmh_enable_backups == .host_configuration.value.bmh_enable_backup_monitoring and
      (.staging_expires_at.value | fromdateiso8601) > now
    ' "$RUNNER_TEMP/staging-outputs.json" > /dev/null
    jq '.host_configuration.value' "$RUNNER_TEMP/staging-outputs.json" > "$RUNNER_TEMP/host.json"
    jq --arg bucket "$TF_STATE_BUCKET" --arg region "$TF_STATE_REGION" \
      --arg domain "$(jq -r '.domain.value | rtrimstr(".")' "$RUNNER_TEMP/staging-outputs.json")" \
      '. + {bmh_certificate_bucket: $bucket, bmh_certificate_region: $region, bmh_domain: $domain}' \
      "$RUNNER_TEMP/host.json" > "$RUNNER_TEMP/configuration.json"
    {
      echo 'active=true'
      echo "instance=$(jq -r .instance_name.value "$RUNNER_TEMP/staging-outputs.json")"
      echo "region=$(jq -r .host_configuration.value.bmh_region "$RUNNER_TEMP/staging-outputs.json")"
    } >> "$GITHUB_OUTPUT"
}

if [ "$#" -ne 1 ]; then
    echo 'Usage: staging.sh prepare_terraform_backend|validate_staging_instance' >&2
    exit 2
fi
case "$1" in
    prepare_terraform_backend) prepare_terraform_backend ;;
    validate_staging_instance) validate_staging_instance ;;
    *) echo "Unknown staging command: $1" >&2; exit 2 ;;
esac
