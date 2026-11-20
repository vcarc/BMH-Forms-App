#!/usr/bin/env bash
# Reads the staging server and its settings from the Terraform remote state (read-only) and reports them to the deploy job.
# Needs ENVIRONMENT, TF_DIR, AWS_ACCOUNT_ID, AWS_REGION, RUNNER_TEMP, GITHUB_OUTPUT and GITHUB_ENV; run it from the repository root.
# An environment that was never applied has no outputs at all: it counts as having no server.
set -euo pipefail

terraform -chdir="$TF_DIR" output -json > "$RUNNER_TEMP/infra-outputs.json"
outputs="$RUNNER_TEMP/infra-outputs.json"
active=$(jq -er '.instance_enabled.value as $enabled | if . == {} then "false" elif $enabled == true or $enabled == false then ($enabled | tostring) else error("Invalid instance_enabled output") end' "$outputs")
instance='' region='' configuration=''
if [ "$active" = true ]; then
  # The outputs must describe this environment and this AWS account.
  jq -e --arg environment "$ENVIRONMENT" --arg account "$AWS_ACCOUNT_ID" \
    '.host_configuration.value | .bmh_environment == $environment and .bmh_account_id == $account' "$outputs" > /dev/null \
    || { echo "::error::The Terraform host outputs do not match the $ENVIRONMENT environment."; exit 1; }
  # The shared state bucket also holds the certificate cache.
  jq --arg bucket "bmh-terraform-state-$AWS_ACCOUNT_ID-$AWS_REGION" --arg region "$AWS_REGION" \
    '.host_configuration.value + {bmh_certificate_bucket: $bucket, bmh_certificate_region: $region, bmh_domain: (.domain.value | rtrimstr("."))}' \
    "$outputs" > "$RUNNER_TEMP/configuration.json"
  # Without the account ID and the bucket name that contains it; the deploy job rebuilds the bucket from its own settings.
  configuration=$(jq -c 'del(.bmh_account_id, .bmh_certificate_bucket)' "$RUNNER_TEMP/configuration.json")
  case "$configuration" in *"$AWS_ACCOUNT_ID"*) echo "::error::The host configuration still contains the AWS account ID."; exit 1 ;; esac
  instance=$(jq -r .instance_name.value "$outputs")
  region=$(jq -r .host_configuration.value.bmh_region "$outputs")
fi
printf 'active=%s\ninstance=%s\nregion=%s\nconfiguration=%s\n' "$active" "$instance" "$region" "$configuration" >> "$GITHUB_OUTPUT"
printf 'HOST_ACTIVE=%s\nHOST_INSTANCE=%s\nHOST_REGION=%s\n' "$active" "$instance" "$region" >> "$GITHUB_ENV"
