#!/usr/bin/env bash
# Reads the AWS account and the regions from the environment's reviewed terraform.tfvars.json and puts them in GITHUB_ENV.
# Needs TF_VALUES (infra/environments/<name>) and GITHUB_ENV; run it from the repository root.
# Used by the infra-setup action and by the deploy job, so the checks exist once.
set -euo pipefail

tfvars="$TF_VALUES/terraform.tfvars.json"
region_pattern='^[a-z]{2}(-[a-z]+)+-[0-9]+$'

jq -e 'type == "object"' "$tfvars" > /dev/null || { echo "::error::$tfvars is not a JSON object."; exit 1; }
account=$(jq -r '.aws_account_id // empty' "$tfvars")
region=$(jq -r '.aws_region // empty' "$tfvars")
ssm_region=$(jq -r '.ssm_region // empty' "$tfvars")

[[ "$account" =~ ^[0-9]{12}$ ]] || { echo "::error::aws_account_id in $tfvars must be a 12-digit account ID."; exit 1; }
[[ "$region" =~ $region_pattern ]] || { echo "::error::aws_region in $tfvars must be a valid AWS region."; exit 1; }
[[ "$ssm_region" =~ $region_pattern ]] || { echo "::error::ssm_region in $tfvars must be a valid AWS region."; exit 1; }

printf 'AWS_ACCOUNT_ID=%s\nAWS_REGION=%s\nSSM_REGION=%s\n' "$account" "$region" "$ssm_region" >> "$GITHUB_ENV"
