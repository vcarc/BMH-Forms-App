#!/usr/bin/env bash
# Terraform steps of the infrastructure workflow (.github/workflows/infrastructure.yml).
# Where the environment runs comes from the repository variables AWS_ACCOUNT_ID,
# AWS_REGION and SSM_REGION; what it contains comes from infra/environments/$ENVIRONMENT.
#
# Reads:  ENVIRONMENT (staging|production), TF_DIR, INFRA_ACTION (plan|create|destroy)
# Writes: files in $RUNNER_TEMP only (inputs, backend config, plan); nothing in the repository.
set -euo pipefail
umask 077

fail() { printf '%s\n' "$*" >&2; exit 1; }
require_environment() {
  case "${ENVIRONMENT:-}" in staging|production) ;; *) fail 'ENVIRONMENT must be staging or production.' ;; esac
  test -d "${TF_DIR:?}" || fail "Terraform directory does not exist: $TF_DIR"
}
# plan and create preview the same change; destroy turns the instance off.
mode() {
  case "${INFRA_ACTION:-}" in plan|create) echo create ;; destroy) echo destroy ;; *) fail 'INFRA_ACTION must be plan, create or destroy.' ;; esac
}

# Validate the settings and write the Terraform inputs and backend config.
prepare() {
  require_environment
  local configuration="$TF_DIR/environment.tfvars.json" bucket aws_env="$ENVIRONMENT"
  [[ "${AWS_ACCOUNT_ID:-}" =~ ^[0-9]{12}$ ]] || fail 'Set the AWS_ACCOUNT_ID repository variable to a 12-digit account ID.'
  [[ "${AWS_REGION:-}" =~ ^[a-z]{2}(-[a-z]+)+-[0-9]+$ ]] || fail 'Set the AWS_REGION repository variable to a valid AWS region.'
  [[ "${SSM_REGION:-}" =~ ^[a-z]{2}(-[a-z]+)+-[0-9]+$ ]] || fail 'Set the SSM_REGION repository variable to a valid AWS region.'
  # Live production resources are named "prod"; this is the only place that maps it.
  [ "$ENVIRONMENT" != production ] || aws_env=prod
  bucket="bmh-terraform-state-${AWS_ACCOUNT_ID}-${AWS_REGION}"
  jq -e --arg aws_env "$aws_env" '
    ((has("aws_account_id") or has("aws_region") or has("ssm_region")) | not) and
    .manage_environment == true and
    .host_user_name == ("bmh-app-" + $aws_env) and
    (.secret_values // {} | length == 0) and (.secret_versions // {} | length == 0) and
    (.dns_record == null or .dns_record.name == .app_parameters.domain) and
    ((.permissions_boundaries // {}) | all(.[]; test("^bmh-(staging|prod)-(app|backup|restore)-boundary$")))
  ' "$configuration" >/dev/null || fail "$configuration does not meet the environment rules."
  jq -S --arg account "$AWS_ACCOUNT_ID" --arg region "$AWS_REGION" --arg ssm_region "$SSM_REGION" '
    . + {aws_account_id: $account, aws_region: $region, ssm_region: $ssm_region} |
    .permissions_boundaries = ((.permissions_boundaries // {}) | with_entries(.value = ("arn:aws:iam::" + $account + ":policy/" + .value)))
  ' "$configuration" > "$RUNNER_TEMP/infra-inputs.json"
  {
    printf 'bucket = "%s"\nkey = "bmh/%s/terraform.tfstate"\nregion = "%s"\n' "$bucket" "$ENVIRONMENT" "$AWS_REGION"
    printf 'encrypt = true\nuse_lockfile = true\nallowed_account_ids = ["%s"]\n' "$AWS_ACCOUNT_ID"
  } > "$RUNNER_TEMP/backend.hcl"
  {
    printf 'AWS_ENV_NAME=%s\n' "$aws_env"
    printf 'PLAN_DIR=%s/plan\n' "$RUNNER_TEMP"
    printf 'TF_STATE_BUCKET=%s\nTF_STATE_REGION=%s\n' "$bucket" "$AWS_REGION"
  } >> "$GITHUB_ENV"
}

# Identity of a saved plan: it can only be applied by the run that created it.
plan_metadata() {
  jq -n --arg revision "$GITHUB_SHA" --arg run "$GITHUB_RUN_ID" \
    --arg attempt "$GITHUB_RUN_ATTEMPT" --arg environment "$ENVIRONMENT" \
    --arg action "$INFRA_ACTION" --arg terraform "$TERRAFORM_VERSION" \
    --arg workspace "$GITHUB_WORKSPACE" --arg os "$RUNNER_OS" --arg arch "$RUNNER_ARCH" \
    --arg configuration "$(cat "$RUNNER_TEMP/infra-inputs.json" "$RUNNER_TEMP/backend.hcl" | sha256sum | cut -d' ' -f1)" \
    --arg sha256 "$(sha256sum "$PLAN_DIR/plan.tfplan" | cut -d' ' -f1)" \
    '{revision:$revision,run:$run,attempt:$attempt,environment:$environment,action:$action,terraform:$terraform,workspace:$workspace,os:$os,arch:$arch,configuration:$configuration,sha256:$sha256}'
}

plan() {
  require_environment
  local enabled=true result=0
  [ "$(mode)" = create ] || enabled=false
  jq --argjson enabled "$enabled" '. + {instance_enabled: $enabled}' \
    "$RUNNER_TEMP/infra-inputs.json" > "$RUNNER_TEMP/plan-vars.json"
  mkdir -p "$PLAN_DIR"
  terraform -chdir="$TF_DIR" plan -input=false -detailed-exitcode \
    -var-file="$RUNNER_TEMP/plan-vars.json" -out="$PLAN_DIR/plan.tfplan" || result=$?
  case "$result" in 0) echo 'changes=false' >> "$GITHUB_OUTPUT" ;; 2) echo 'changes=true' >> "$GITHUB_OUTPUT" ;; *) return "$result" ;; esac
  terraform -chdir="$TF_DIR" show -json "$PLAN_DIR/plan.tfplan" > "$RUNNER_TEMP/plan.json"
  terraform -chdir="$TF_DIR" show -no-color "$PLAN_DIR/plan.tfplan" > "$PLAN_DIR/plan.txt"
  plan_metadata > "$PLAN_DIR/metadata.json"
}

# Reject plans that touch more than the action allows.
#   create/plan: no deletes or replacements, ever.
#   destroy:     only the disposable resources listed in the environment's plan-policy.json,
#                and only when they are the expected ones. Never for production.
plan_guard() {
  require_environment
  local policy_file="$TF_DIR/plan-policy.json" policy='{"disposable":[]}'
  if [ "$(mode)" = destroy ]; then
    [ "$ENVIRONMENT" != production ] || fail 'Production cannot be destroyed by this workflow.'
    test -f "$policy_file" || fail "Destroy needs $policy_file."
    policy=$(cat "$policy_file")
  fi
  jq -e --arg mode "$(mode)" --arg aws_env "${AWS_ENV_NAME:?}" --argjson policy "$policy" \
    --slurpfile configurations "$RUNNER_TEMP/infra-inputs.json" '
    $configurations[0] as $expected |
    all(.resource_changes[]?;
      .change.actions == ["no-op"] or (.mode == "data" and .change.actions == ["read"]) or
      ($mode == "create" and (.change.actions == ["create"] or .change.actions == ["update"])) or
      ($mode == "destroy" and .change.actions == ["delete"] and
        (.address as $address | .type as $type | .change.before as $before |
          any($policy.disposable[]; .address == $address and .type == $type) and
          (if $type == "aws_lightsail_instance" then
            $before.name == $expected.instance_name and $before.tags_all.Project == "BMH" and $before.tags_all.Environment == $aws_env
          elif $type == "aws_route53_record" then
            ($before.name | rtrimstr(".")) == ($expected.dns_record.name | rtrimstr(".")) and $before.zone_id == $expected.dns_record.zone_id and $before.type == "A"
          elif $type == "aws_lightsail_instance_public_ports" then $before.instance_name == $expected.instance_name
          elif $type == "aws_cloudwatch_metric_alarm" then $before.namespace == "BMH/Backups" and $before.dimensions.Environment == $aws_env
          else false end)))
    )
  ' "$RUNNER_TEMP/plan.json" >/dev/null || fail "Plan rejected by the $ENVIRONMENT $INFRA_ACTION policy. Review the plan and $TF_DIR/plan-policy.json."
}

# Write the plan to the run page. POLICY_RESULT is the outcome of plan_guard.
plan_summary() {
  local add change replace destroy limit=153600
  add=$(jq '[.resource_changes[]?.change.actions | select(. == ["create"])] | length' "$RUNNER_TEMP/plan.json")
  change=$(jq '[.resource_changes[]?.change.actions | select(. == ["update"])] | length' "$RUNNER_TEMP/plan.json")
  replace=$(jq '[.resource_changes[]?.change.actions | select(index("delete") and index("create"))] | length' "$RUNNER_TEMP/plan.json")
  destroy=$(jq '[.resource_changes[]?.change.actions | select(. == ["delete"])] | length' "$RUNNER_TEMP/plan.json")
  {
    printf '### %s · %s\n\n' "$ENVIRONMENT" "$INFRA_ACTION"
    if [ $((add + change + replace + destroy)) -eq 0 ]; then
      printf '➖ No infrastructure changes · Apply will be skipped.\n\n'
    else
      printf '✅ Plan created · %s create, %s update, %s replace, %s delete\n\n' "$add" "$change" "$replace" "$destroy"
    fi
    if [ "${POLICY_RESULT:-}" = success ]; then printf '✅ Plan policy passed\n\n'; else printf '❌ Plan policy rejected this plan · it will not be applied\n\n'; fi
    printf '<details><summary>Show Terraform plan</summary>\n\n<pre>%s</pre>\n\n</details>\n\n' \
      "$(head -c "$limit" "$PLAN_DIR/plan.txt" | iconv -c -f UTF-8 -t UTF-8 | sed -e 's/\&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g')"
    if [ "$(wc -c < "$PLAN_DIR/plan.txt" | tr -d ' ')" -gt "$limit" ]; then
      printf 'The displayed plan is truncated at 150 KiB. Download the full plan text from the plan artifact.\n\n'
    fi
    # shellcheck disable=SC2016 # backticks are markdown, not command substitution
    printf 'Commit: `%s` · Run: `%s`\n' "${GITHUB_SHA:0:12}" "$GITHUB_RUN_ID"
  } >> "$GITHUB_STEP_SUMMARY"
}

# Apply only the plan this run saved, unchanged.
verify_plan() {
  { test -f "$PLAN_DIR/plan.tfplan" && test -f "$PLAN_DIR/metadata.json"; } || fail 'The saved plan is missing.'
  test "$(jq -S . "$PLAN_DIR/metadata.json")" = "$(plan_metadata | jq -S .)" ||
    fail 'The saved plan does not match this run, commit or configuration. Re-run all jobs.'
  terraform -chdir="$TF_DIR" show -json "$PLAN_DIR/plan.tfplan" > "$RUNNER_TEMP/plan.json"
}

# Application parameters that Terraform does not own must already exist in SSM.
check_parameters() {
  python3 -m venv "$RUNNER_TEMP/bmh-parameters"
  "$RUNNER_TEMP/bmh-parameters/bin/pip" install --quiet --require-hashes -r requirements/base.txt
  "$RUNNER_TEMP/bmh-parameters/bin/python" scripts/setup_credentials.py --check-only \
    --environment "${AWS_ENV_NAME:?}" --configuration "$RUNNER_TEMP/infra-inputs.json" \
    --ssm-region "$SSM_REGION" --account-id "$AWS_ACCOUNT_ID"
}

apply_plan() {
  terraform -chdir="$TF_DIR" apply -input=false "$PLAN_DIR/plan.tfplan"
}

# One summary line for a finished job. JOB_STATUS is the job's status.
job_summary() {
  if [ "${JOB_STATUS:-}" = success ]; then printf '✅ %s\n' "$1"; else printf '❌ %s\n' "$2"; fi >> "$GITHUB_STEP_SUMMARY"
}

cleanup() {
  rm -rf "${PLAN_DIR:-/nonexistent}"
  rm -f "$RUNNER_TEMP/infra-inputs.json" "$RUNNER_TEMP/infra-outputs.json" "$RUNNER_TEMP/plan-vars.json" \
    "$RUNNER_TEMP/plan.json" "$RUNNER_TEMP/backend.hcl" "$RUNNER_TEMP/host.json" "$RUNNER_TEMP/configuration.json"
}

command="${1:-}"
case "$command" in
  prepare|plan|plan_guard|plan_summary|verify_plan|check_parameters|apply_plan|job_summary|cleanup) ;;
  *) fail "Unknown command: $command" ;;
esac
shift
"$command" "$@"
