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
# rehearsal_required=true|false: whether prod may follow only a staging that really deployed in this run. On a push, for each selected environment that does not hold
#   synthetic data only (prod today), the baseline is the revision it last released: the tag deployed/<environment> (moved by record_release.sh after each successful deploy).
#   It is true when a path listed in risky_paths below changed between that tag and SHA, or when the baseline is unknown (no tag, or a tag that is not a commit of this
#   checkout, or a failing diff). Comparing with the tag, not with the previous commit of the push, means a risky change that prod never received (staging was off, a run was
#   cancelled) keeps prod held until it is deployed. The checkout needs the tags and the history (fetch-depth: 0). Reads SHA (the pushed commit).
#   False on pull_request and workflow_dispatch.
# Downgrade guard (push): when the tag deployed/<environment> of a selected environment that may hold real data exists and is not an ancestor of SHA, a newer revision is already released
#   (for example an old run was re-run): that environment is not selected, one summary line says nothing was changed. A tag equal to SHA or an ancestor of it passes. Synthetic environments are unaffected.
# Fails with exit 1 when the event is not a pull_request and REF is not refs/heads/main (CD only publishes and deploys from main).
# Writes one line per environment saying why it is or is not in scope, and one line about the staging rehearsal, to GITHUB_STEP_SUMMARY when that variable is set.
set -euo pipefail

if [ "$EVENT_NAME" != pull_request ] && [ "${REF:-}" != refs/heads/main ]; then
  echo "::error::CD only publishes and deploys from main."
  exit 1
fi

environments=(staging prod)
# Paths that CI never runs against a real host and that the automatic rollback cannot undo (it restores only the image): a change here must be
# rehearsed by a real staging deploy in the same run before prod follows. It lists the Terraform and Ansible code, the Nginx and compose files, the units
# in deploy/ that Ansible installs, the scripts that run on the server or drive the deploy, the SSH actions, the release workflows, the tool versions and the migrations.
risky_paths=(infra/ nginx/ deploy/ docker-compose.prod.yml scripts/deploy.sh scripts/backup.sh scripts/server-maintenance.sh scripts/restore.sh
  scripts/ci/roll_back.sh scripts/ci/read_host_outputs.sh scripts/ci/open_ssh_ports.sh .github/workflows/release-environment.yml
  .github/workflows/infra.yml .github/actions/ssh- versions.env migrations/)
declare -A selected=([staging]=false [prod]=false)
declare -A newer=()  # environment -> the newer revision it already released (downgrade guard)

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

is_risky() {
  local path="$1" risky
  for risky in "${risky_paths[@]}"; do
    if [ "$path" = "$risky" ] || { [[ "$path" == "$risky"* ]] && { [ "${risky: -1}" = / ] || [ "${risky: -1}" = - ]; }; }; then return 0; fi
  done
  return 1
}

rehearsal_required=false
rehearsal_reason='this is not a push, so nothing needs a rehearsal'
if [ "$EVENT_NAME" = push ]; then
  rehearsal_reason='no environment that may hold real data is selected'
  for environment in "${environments[@]}"; do
    if [ "${selected[$environment]}" != true ] || jq -e '.synthetic_data // false' "$(tfvars_of "$environment")" > /dev/null; then continue; fi
    # A tag that is not an ancestor of SHA means a newer revision is already released (an old run was re-run): releasing SHA would downgrade the environment.
    # Only exit code 1 means "not an ancestor"; any other failure (unknown SHA) falls through to the diff below, which then counts as risky.
    if tag="$(git rev-parse -q --verify "refs/tags/deployed/$environment^{commit}" 2> /dev/null)"; then
      ancestor=0
      git merge-base --is-ancestor "$tag" "${SHA:-}" 2> /dev/null || ancestor=$?
      if [ "$ancestor" = 1 ]; then
        selected[$environment]=false
        newer[$environment]="${tag:0:7}"
        continue
      fi
    fi
    if ! tag="$(git rev-parse -q --verify "refs/tags/deployed/$environment^{commit}" 2> /dev/null)" \
      || ! changed="$(git diff --no-renames --name-only "$tag" "${SHA:-}" 2> /dev/null)"; then
      rehearsal_required=true
      rehearsal_reason="no release recorded for $environment, so everything counts as changed"
      break
    fi
    rehearsal_reason="$environment last released ${tag:0:7} and no risky file changed since"
    while IFS= read -r path; do
      if [ -n "$path" ] && is_risky "$path"; then
        rehearsal_required=true
        rehearsal_reason="$environment last released ${tag:0:7}; $path changed since and CI does not run it against a real host"
        break 2
      fi
    done <<< "$changed"
  done
fi

if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  for environment in "${environments[@]}"; do
    if [ -n "${newer[$environment]:-}" ]; then
      echo "- **$environment** was not released: a newer revision (${newer[$environment]}) is already released, so nothing was changed." >> "$GITHUB_STEP_SUMMARY"
    elif [ "${selected[$environment]}" = true ]; then
      echo "- **$environment** is in scope: $yes." >> "$GITHUB_STEP_SUMMARY"
    else
      echo "- **$environment** is not in scope: $no." >> "$GITHUB_STEP_SUMMARY"
    fi
  done
  if [ "$rehearsal_required" = true ]; then
    echo "- Staging must deploy before prod: $rehearsal_reason." >> "$GITHUB_STEP_SUMMARY"
  else
    echo "- Staging does not have to deploy before prod: $rehearsal_reason." >> "$GITHUB_STEP_SUMMARY"
  fi
fi

printf 'staging=%s\nprod=%s\nterraform_action=%s\nrehearsal_required=%s\n' "${selected[staging]}" "${selected[prod]}" "$terraform_action" "$rehearsal_required" >> "$GITHUB_OUTPUT"
