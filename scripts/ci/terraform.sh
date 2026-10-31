#!/usr/bin/env bash
# Terraform steps of the infrastructure workflow (.github/workflows/infrastructure.yml).
# What an environment is (account, regions, server, DNS) is the committed
# infra/environments/$ENVIRONMENT/terraform.tfvars, and the state bucket is the backend block in its
# versions.tf. The only input from outside the repository is ALLOWED_CIDRS (the environment's
# *_ALLOWED_CIDRS repository variable): the addresses allowed to reach SSH and HTTPS. No input or backend file is generated.
#
# Reads:  ENVIRONMENT (staging|prod), TF_DIR, INFRA_ACTION (plan|apply|destroy), ACTION_TITLE (the option chosen, for the summary),
#         ALLOWED_CIDRS (prepare)
# Writes: files in $RUNNER_TEMP only (plan, outputs); nothing in the repository.
set -euo pipefail
umask 077

fail() { printf '%s\n' "$*" >&2; exit 1; }
require_environment() {
  case "${ENVIRONMENT:-}" in staging|prod) ;; *) fail 'ENVIRONMENT must be staging or prod.' ;; esac
  test -d "${TF_DIR:?}" || fail "Terraform directory does not exist: $TF_DIR"
}
# plan and apply preview the same change; destroy turns the instance off.
mode() {
  case "${INFRA_ACTION:-}" in plan|apply) echo apply ;; destroy) echo destroy ;; *) fail 'INFRA_ACTION must be plan, apply or destroy.' ;; esac
}

# Read a string value from the environment's terraform.tfvars.
tfvar() { sed -n "s/^$1[[:space:]]*=[[:space:]]*\"\(.*\)\"[[:space:]]*\$/\1/p" "$TF_DIR/terraform.tfvars"; }

# Check the committed configuration and hand the AWS settings and the allowed addresses to the later steps.
prepare() {
  require_environment
  local tfvars="$TF_DIR/terraform.tfvars" account region parameter_region cidrs forbidden variable
  test -f "$tfvars" || fail "$tfvars does not exist."
  account=$(tfvar aws_account_id) region=$(tfvar aws_region) parameter_region=$(tfvar ssm_region)
  [[ "$account" =~ ^[0-9]{12}$ ]] || fail "aws_account_id in $tfvars must be a 12-digit account ID."
  [[ "$region" =~ ^[a-z]{2}(-[a-z]+)+-[0-9]+$ ]] || fail "aws_region in $tfvars must be a valid AWS region."
  [[ "$parameter_region" =~ ^[a-z]{2}(-[a-z]+)+-[0-9]+$ ]] || fail "ssm_region in $tfvars must be a valid AWS region."
  # The reviewed configuration never carries secret values; secret_values and secret_versions may only be empty.
  forbidden=$(grep -E '^[[:space:]]*(secret_values|secret_versions)[[:space:]]*=' "$tfvars" | grep -Ev '=[[:space:]]*\{\}[[:space:]]*$' || true)
  [ -z "$forbidden" ] || fail "$tfvars must not set secret values: $forbidden"
  # Comma-separated IPv4 CIDRs; Terraform's own variable validation rejects world-open SSH.
  variable="$(printf '%s' "$ENVIRONMENT" | tr '[:lower:]' '[:upper:]')_ALLOWED_CIDRS"
  [ -n "${ALLOWED_CIDRS:-}" ] || fail "Set the $variable repository variable (Settings > Secrets and variables > Actions > Variables, not an environment variable) to the CIDRs allowed to reach the server, such as 203.0.113.10/32."
  cidrs=$(printf '%s' "$ALLOWED_CIDRS" | tr -d ' ' | jq -Rc 'split(",")')
  jq -e 'all(.[]; test("^([0-9]{1,3}[.]){3}[0-9]{1,3}/[0-9]{1,2}$"))' <<< "$cidrs" >/dev/null || fail "$variable must be a comma-separated list of IPv4 CIDRs."
  {
    printf 'AWS_ACCOUNT_ID=%s\nAWS_REGION=%s\nSSM_REGION=%s\n' "$account" "$region" "$parameter_region"
    printf 'TF_VAR_ssh_cidrs=%s\nTF_VAR_https_cidrs=%s\n' "$cidrs" "$cidrs"
    printf 'PLAN_DIR=%s/plan\n' "$RUNNER_TEMP"
  } >> "$GITHUB_ENV"
}

# Identity of a saved plan: it can only be applied by the run that created it.
plan_metadata() {
  jq -n --arg revision "$GITHUB_SHA" --arg run "$GITHUB_RUN_ID" \
    --arg attempt "$GITHUB_RUN_ATTEMPT" --arg environment "$ENVIRONMENT" \
    --arg action "$INFRA_ACTION" --arg terraform "$TERRAFORM_VERSION" \
    --arg workspace "$GITHUB_WORKSPACE" --arg os "$RUNNER_OS" --arg arch "$RUNNER_ARCH" \
    --arg sha256 "$(sha256sum "$PLAN_DIR/plan.tfplan" | cut -d' ' -f1)" \
    '{revision:$revision,run:$run,attempt:$attempt,environment:$environment,action:$action,terraform:$terraform,workspace:$workspace,os:$os,arch:$arch,sha256:$sha256}'
}

plan() {
  require_environment
  local enabled=true result=0 switch=()
  [ "$(mode)" = apply ] || enabled=false
  # Only staging has a disposable server. Its terraform.tfvars keeps instance_enabled false and each action sets it here.
  if [ "$ENVIRONMENT" = staging ]; then switch=(-var "instance_enabled=$enabled"); fi
  mkdir -p "$PLAN_DIR"
  terraform -chdir="$TF_DIR" plan -input=false -detailed-exitcode ${switch[@]+"${switch[@]}"} \
    -out="$PLAN_DIR/plan.tfplan" || result=$?
  case "$result" in 0) echo 'changes=false' >> "$GITHUB_OUTPUT" ;; 2) echo 'changes=true' >> "$GITHUB_OUTPUT" ;; *) return "$result" ;; esac
  terraform -chdir="$TF_DIR" show -json "$PLAN_DIR/plan.tfplan" > "$RUNNER_TEMP/plan.json"
  terraform -chdir="$TF_DIR" show -no-color "$PLAN_DIR/plan.tfplan" > "$PLAN_DIR/plan.txt"
  plan_metadata > "$PLAN_DIR/metadata.json"
}

# Reject plans that touch more than the action allows.
#   apply/plan:  no deletes or replacements, ever.
#   destroy:     only the disposable resources listed in the environment's plan-policy.json,
#                and only when they are the expected ones. Never for production.
plan_guard() {
  require_environment
  local policy_file="$TF_DIR/plan-policy.json" policy='{"disposable":[]}'
  if [ "$(mode)" = destroy ]; then
    [ "$ENVIRONMENT" != prod ] || fail 'Production cannot be destroyed by this workflow.'
    test -f "$policy_file" || fail "Destroy needs $policy_file."
    policy=$(cat "$policy_file")
  fi
  # The expected names are the variable values recorded in the plan itself.
  jq -e --arg mode "$(mode)" --arg environment "$ENVIRONMENT" --argjson policy "$policy" '
    (.variables // {} | map_values(.value)) as $expected |
    all(.resource_changes[]?;
      .change.actions == ["no-op"] or (.mode == "data" and .change.actions == ["read"]) or
      ($mode == "apply" and (.change.actions == ["create"] or .change.actions == ["update"])) or
      ($mode == "destroy" and .change.actions == ["delete"] and
        (.address as $address | .type as $type | .change.before as $before |
          any($policy.disposable[]; .address == $address and .type == $type) and
          (if $type == "aws_lightsail_instance" then
            $before.name == $expected.instance_name and $before.tags_all.Project == "BMH" and $before.tags_all.Environment == $environment
          elif $type == "aws_route53_record" then
            ($before.name | rtrimstr(".")) == ($expected.dns_record.name | rtrimstr(".")) and $before.zone_id == $expected.dns_record.zone_id and $before.type == "A"
          elif $type == "aws_lightsail_instance_public_ports" then $before.instance_name == $expected.instance_name
          elif $type == "aws_cloudwatch_metric_alarm" then $before.namespace == "BMH/Backups" and $before.dimensions.Environment == $environment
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
    printf '### %s - %s\n\n' "$ENVIRONMENT" "$ACTION_TITLE"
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
  jq '.variables | map_values(.value)' "$RUNNER_TEMP/plan.json" > "$RUNNER_TEMP/plan-inputs.json"
  "$RUNNER_TEMP/bmh-parameters/bin/python" scripts/setup_credentials.py --check-only \
    --environment "$ENVIRONMENT" --configuration "$RUNNER_TEMP/plan-inputs.json" \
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
  rm -f "$RUNNER_TEMP/plan.json" "$RUNNER_TEMP/plan-inputs.json" "$RUNNER_TEMP/infra-outputs.json" \
    "$RUNNER_TEMP/host.json" "$RUNNER_TEMP/configuration.json"
}

command="${1:-}"
case "$command" in
  prepare|plan|plan_guard|plan_summary|verify_plan|check_parameters|apply_plan|job_summary|cleanup) ;;
  *) fail "Unknown command: $command" ;;
esac
shift
"$command" "$@"
