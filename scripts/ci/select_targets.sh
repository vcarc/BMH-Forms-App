#!/usr/bin/env bash
# Decides which environments (staging, prod) this CD run works on and which Terraform action it runs. Writes staging=true|false, prod=true|false
# and terraform_action=Apply|Plan|(empty) to GITHUB_OUTPUT.
# Needs EVENT_NAME (push, pull_request or workflow_dispatch), REQUESTED_ENVIRONMENT (staging or prod; only for workflow_dispatch, empty otherwise)
# and GITHUB_OUTPUT; run it from the repository root. It reads infra/environments/<environment>/terraform.tfvars.json.
# Also reads ACTION (the manual action input; empty on push and pull_request) and REF (github.ref); a missing ACTION or REF counts as empty.
# terraform_action: empty when ACTION is 'Deploy Existing Image' (the manual rollback skips Terraform); Apply when REF is refs/heads/main and the
#   event is not a pull_request; Plan otherwise (pull requests and anything not on main).
#   push:              an environment is deployed only when its tfvars file exists and sets dns_record (it owns its domain).
#   pull_request:      an environment is planned when its tfvars file exists.
#   workflow_dispatch: only the requested environment is selected, whatever its tfvars says; a missing tfvars file stops the run.
set -euo pipefail

environments=(staging prod)
declare -A selected=([staging]=false [prod]=false)

tfvars_of() { printf 'infra/environments/%s/terraform.tfvars.json' "$1"; }

case "$EVENT_NAME" in
  workflow_dispatch)
    case "${REQUESTED_ENVIRONMENT:-}" in
      staging | prod) ;;
      *) echo "::error::The environment must be staging or prod (got '${REQUESTED_ENVIRONMENT:-}')."; exit 1 ;;
    esac
    [ -f "$(tfvars_of "$REQUESTED_ENVIRONMENT")" ] \
      || { echo "::error::$(tfvars_of "$REQUESTED_ENVIRONMENT") does not exist, so $REQUESTED_ENVIRONMENT is not set up."; exit 1; }
    selected[$REQUESTED_ENVIRONMENT]=true ;;
  push)
    for environment in "${environments[@]}"; do
      if [ -f "$(tfvars_of "$environment")" ] && jq -e '.dns_record != null' "$(tfvars_of "$environment")" > /dev/null; then
        selected[$environment]=true
      fi
    done ;;
  pull_request)
    for environment in "${environments[@]}"; do
      if [ -f "$(tfvars_of "$environment")" ]; then selected[$environment]=true; fi
    done ;;
  *) echo "::error::Unsupported event '$EVENT_NAME'."; exit 1 ;;
esac

if [ "${ACTION:-}" = 'Deploy Existing Image' ]; then
  terraform_action=''
elif [ "${REF:-}" = refs/heads/main ] && [ "$EVENT_NAME" != pull_request ]; then
  terraform_action=Apply
else
  terraform_action=Plan
fi

printf 'staging=%s\nprod=%s\nterraform_action=%s\n' "${selected[staging]}" "${selected[prod]}" "$terraform_action" >> "$GITHUB_OUTPUT"
