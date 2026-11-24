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
#   workflow_dispatch: only the requested environment is selected, whatever its tfvars says; a missing tfvars file stops the run. An environment whose
#     tfvars does not set synthetic_data to true (it may hold real data; prod today) accepts only the action 'Deploy Existing Image': it is deployed
#     from an image that already passed the release tests, and a push to main builds and releases it after staging.
# Fails with exit 1 when the event is not a pull_request and REF is not refs/heads/main (CD only publishes and deploys from main).
# Writes one line per environment saying why it is or is not in scope to GITHUB_STEP_SUMMARY when that variable is set.
set -euo pipefail

if [ "$EVENT_NAME" != pull_request ] && [ "${REF:-}" != refs/heads/main ]; then
  echo "::error::CD only publishes and deploys from main."
  exit 1
fi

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
    if [ "${ACTION:-}" != 'Deploy Existing Image' ] && ! jq -e '.synthetic_data // false' "$(tfvars_of "$REQUESTED_ENVIRONMENT")" > /dev/null; then
      echo "::error::$REQUESTED_ENVIRONMENT may hold real data: it is deployed only from an image that already passed the release tests. A push to main builds it and releases it after staging; for a manual release use Deploy Existing Image with the full commit."
      exit 1
    fi
    selected[$REQUESTED_ENVIRONMENT]=true
    yes='it was chosen for this manual run'; no='it was not chosen for this manual run' ;;
  push)
    yes='its terraform.tfvars.json sets dns_record, so it owns its domain'; no='it has no terraform.tfvars.json or it does not set dns_record'
    for environment in "${environments[@]}"; do
      if [ -f "$(tfvars_of "$environment")" ] && jq -e '.dns_record != null' "$(tfvars_of "$environment")" > /dev/null; then
        selected[$environment]=true
      fi
    done ;;
  pull_request)
    yes='its terraform.tfvars.json exists, so its plan is shown'; no='it has no terraform.tfvars.json'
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

if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  for environment in "${environments[@]}"; do
    if [ "${selected[$environment]}" = true ]; then
      echo "- **$environment** is in scope: $yes." >> "$GITHUB_STEP_SUMMARY"
    else
      echo "- **$environment** is not in scope: $no." >> "$GITHUB_STEP_SUMMARY"
    fi
  done
fi

printf 'staging=%s\nprod=%s\nterraform_action=%s\n' "${selected[staging]}" "${selected[prod]}" "$terraform_action" >> "$GITHUB_OUTPUT"
