#!/usr/bin/env bash
# Reads the environment's server and its settings from the Terraform remote state (read-only) and reports them to the deploy job.
# Writes active, instance, region, address (the server's public address), dns_managed (true when Terraform owns the domain's DNS record) and configuration.
# Needs ENVIRONMENT, TF_ROOT (infra/environments), AWS_ACCOUNT_ID, RUNNER_TEMP and GITHUB_OUTPUT; run it from the repository root.
# An active server without an address fails here, before any deploy (a late failure would roll back a good release).
# An environment that was never applied has no outputs at all: it counts as having no server.
set -euo pipefail

terraform -chdir="$TF_ROOT" output -json > "$RUNNER_TEMP/infra-outputs.json"
outputs="$RUNNER_TEMP/infra-outputs.json"
active=$(jq -er '.instance_enabled.value as $enabled | if . == {} then "false" elif $enabled == true or $enabled == false then ($enabled | tostring) else error("Invalid instance_enabled output") end' "$outputs")
instance='' region='' address='' dns_managed=false configuration=''
if [ "$active" = true ]; then
  # The outputs must describe this environment and this AWS account.
  jq -e --arg environment "$ENVIRONMENT" --arg account "$AWS_ACCOUNT_ID" \
    '.host_configuration.value | .bmh_environment == $environment and .bmh_account_id == $account' "$outputs" > /dev/null \
    || { echo "::error::The Terraform host outputs do not match the $ENVIRONMENT environment."; exit 1; }
  jq '.host_configuration.value + {bmh_domain: (.domain.value | rtrimstr("."))}' "$outputs" > "$RUNNER_TEMP/configuration.json"
  # Without the account ID: GitHub drops outputs that contain it, and the deploy job adds it from its own settings.
  configuration=$(jq -c 'del(.bmh_account_id)' "$RUNNER_TEMP/configuration.json")
  case "$configuration" in *"$AWS_ACCOUNT_ID"*) echo "::error::The host configuration still contains the AWS account ID."; exit 1 ;; esac
  instance=$(jq -r .instance_name.value "$outputs")
  region=$(jq -r .host_configuration.value.bmh_region "$outputs")
  address=$(jq -r '.host_configuration.value.bmh_address // ""' "$outputs")
  [ -n "$address" ] || { echo "::error::The Terraform state has no server address for $ENVIRONMENT."; exit 1; }
  dns_managed=$(jq -er '.host_configuration.value.bmh_dns_managed | if type == "boolean" then tostring else error("Invalid bmh_dns_managed output") end' "$outputs")
fi
printf 'active=%s\ninstance=%s\nregion=%s\naddress=%s\ndns_managed=%s\nconfiguration=%s\n' "$active" "$instance" "$region" "$address" "$dns_managed" "$configuration" >> "$GITHUB_OUTPUT"
