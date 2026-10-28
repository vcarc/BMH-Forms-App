#!/usr/bin/env bash
# Shared staging configuration for the infrastructure and application workflows.
# Authentication, Terraform init/plan/apply and Ansible stay in the workflows.
set -euo pipefail
umask 077

prepare_terraform_backend() {
    local configuration="$TF_DIR/environment.tfvars.json" backend="$TF_DIR/backend.config.json"
    jq -e '
      .manage_environment == true and (.aws_account_id | test("^[0-9]{12}$")) and
      (.aws_region | test("^[a-z]{2}(-[a-z]+)+-[0-9]+$")) and
      (.ssm_region | test("^[a-z]{2}(-[a-z]+)+-[0-9]+$")) and
      .host_user_name == "bmh-app-staging" and
      (.secret_values // {} | length == 0) and (.secret_versions // {} | length == 0) and
      .dns_record.name != null and .dns_record.name == .app_parameters.domain
    ' "$configuration" > /dev/null
    jq -e '
      (.bucket | test("^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")) and
      (.region | test("^[a-z]{2}(-[a-z]+)+-[0-9]+$")) and
      .key == "bmh/staging/terraform.tfstate" and
      .encrypt == true and .use_lockfile == true and
      ((keys - ["bucket", "region", "key", "encrypt", "use_lockfile"]) | length == 0)
    ' "$backend" > /dev/null
    jq -S . "$configuration" > "$RUNNER_TEMP/staging-inputs.json"
    cp "$RUNNER_TEMP/staging-inputs.json" "$TF_DIR/terraform.tfvars.json"
    jq -r --arg account "$(jq -r .aws_account_id "$configuration")" '
      "bucket = " + (.bucket | tojson), "key = " + (.key | tojson),
      "region = " + (.region | tojson), "encrypt = true", "use_lockfile = true",
      "allowed_account_ids = [" + ($account | tojson) + "]"
    ' "$backend" > "$TF_DIR/backend.hcl"
    chmod 600 "$RUNNER_TEMP/staging-inputs.json" "$TF_DIR/terraform.tfvars.json" "$TF_DIR/backend.hcl"
    {
        printf 'AWS_ROLE=arn:aws:iam::%s:role/bmh-github-staging\n' "$(jq -r .aws_account_id "$configuration")"
        printf 'AWS_REGION=%s\n' "$(jq -r .aws_region "$configuration")"
        jq -r '"TF_STATE_BUCKET=" + .bucket, "TF_STATE_REGION=" + .region, "TF_STATE_KEY=" + .key' "$backend"
    } >> "$GITHUB_ENV"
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
    jq -e --slurpfile configurations "$RUNNER_TEMP/staging-inputs.json" '
      $configurations[0] as $expected |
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

recover_tainted_parameters() {
    local address addresses name state_json tainted_parameters expected parameter_json ssm_region
    tainted_parameters=''
    ssm_region=$(jq -r '.ssm_region' "$RUNNER_TEMP/staging-inputs.json")
    addresses=$(terraform -chdir="$TF_DIR" state list)

    # Never clear taint outside the two metadata parameters whose partial
    # creation has a deterministic, read-only recovery check below.
    while IFS= read -r address; do
        [ -n "$address" ] || continue
        state_json=$(terraform -chdir="$TF_DIR" state show -json "$address")
        if ! jq -e '.resource.tainted == true' <<< "$state_json" > /dev/null; then
            continue
        fi
        case "$address" in
            'module.environment[0].aws_ssm_parameter.app["db-user"]') tainted_parameters+='db-user ' ;;
            'module.environment[0].aws_ssm_parameter.app["domain"]') tainted_parameters+='domain ' ;;
            *)
                echo "Refusing automatic recovery: unexpected tainted Terraform resource $address." >&2
                return 1
                ;;
        esac
    done <<< "$addresses"

    for name in db-user domain; do
        if [[ " $tainted_parameters " != *" $name "* ]]; then
            continue
        fi
        address="module.environment[0].aws_ssm_parameter.app[\"$name\"]"
        expected=$(jq -er --arg name "$name" '.app_parameters[$name] | strings' \
          "$RUNNER_TEMP/staging-inputs.json")
        if ! parameter_json=$(aws ssm get-parameter --region "$ssm_region" \
          --name "/bmh/staging/$name" \
          --query 'Parameter.{Name:Name,Type:Type,Value:Value}' --output json); then
            echo "Refusing to clear taint: cannot verify /bmh/staging/$name in Parameter Store." >&2
            return 1
        fi
        if ! jq -e --arg name "/bmh/staging/$name" --arg expected "$expected" \
          '.Name == $name and .Type == "String" and .Value == $expected' \
          <<< "$parameter_json" > /dev/null; then
            echo "Refusing to clear taint: /bmh/staging/$name is missing or differs from the versioned String configuration." >&2
            return 1
        fi

        terraform -chdir="$TF_DIR" untaint -lock-timeout=5m "$address" > /dev/null
        echo "Cleared stale Terraform taint after verifying /bmh/staging/$name matches configuration."
    done
}

if [ "$#" -ne 1 ]; then
    echo 'Usage: staging.sh prepare_terraform_backend|validate_staging_instance|recover_tainted_parameters' >&2
    exit 2
fi
case "$1" in
    prepare_terraform_backend) prepare_terraform_backend ;;
    validate_staging_instance) validate_staging_instance ;;
    recover_tainted_parameters) recover_tainted_parameters ;;
    *) echo "Unknown staging command: $1" >&2; exit 2 ;;
esac
