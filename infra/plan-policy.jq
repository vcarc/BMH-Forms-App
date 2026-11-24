# Plan policy: true when every change in a saved Terraform plan (terraform show -json) is allowed, false otherwise.
# Use: jq -e --arg mode apply|destroy --arg environment staging --argjson synthetic_data true|false [--argjson policy "$(cat plan-policy.json)"] -f infra/plan-policy.jq plan.json
#   synthetic_data  the environment's synthetic_data value (infra/environments/<env>/terraform.tfvars.json, false when absent). Only an environment
#                 that holds synthetic data only may be destroyed or have its firewall replaced; any other environment never can.
#   mode apply (also used by plan): only create, update, no-op and read; never a delete or a replacement, except the firewall of this
#                 environment's server when synthetic_data is true: Terraform can only change its rules by replacing it (a new allowed address).
#   both modes: an update of a /bmh/prod/ Parameter Store setting must keep its value: another reader may still use it, so a pipeline run must not change it.
#   mode destroy: only deletes listed in the environment's plan-policy.json, and only the expected ones
#                 (names and tags come from the variables recorded in the plan itself), and only when synthetic_data is true.
# keeps_prod_value is removed together with the prod import blocks once prod is established. Importing existing settings adds tags at most.
def keeps_prod_value:
  if .type == "aws_ssm_parameter" and ((.change.before.name // "") | startswith("/bmh/prod/")) and (.change.actions | index("update"))
  then .change.before.value == .change.after.value
  else true end;

($ARGS.named.policy // {disposable: []}) as $policy |
(.variables // {} | map_values(.value)) as $expected |
$ARGS.named.environment as $environment |
$ARGS.named.synthetic_data as $synthetic |
all(.resource_changes[]?;
  keeps_prod_value and (
  .change.actions == ["no-op"] or (.mode == "data" and .change.actions == ["read"]) or
  ($mode == "apply" and (.change.actions == ["create"] or .change.actions == ["update"])) or
  ($mode == "apply" and $synthetic == true and .type == "aws_lightsail_instance_public_ports" and
    .change.actions == ["delete", "create"] and .change.before.instance_name == $expected.instance_name) or
  ($mode == "destroy" and $synthetic == true and .change.actions == ["delete"] and
    (.address as $address | .type as $type | .change.before as $before |
      any($policy.disposable[]; .address == $address and .type == $type) and
      (if $type == "aws_lightsail_instance" then
        $before.name == $expected.instance_name and $before.tags_all.Project == "BMH" and $before.tags_all.Environment == $environment
      elif $type == "aws_route53_record" then
        ($before.name | rtrimstr(".")) == ($expected.dns_record.name | rtrimstr(".")) and $before.zone_id == $expected.dns_record.zone_id and $before.type == "A"
      elif $type == "aws_lightsail_instance_public_ports" then $before.instance_name == $expected.instance_name
      elif $type == "aws_cloudwatch_metric_alarm" then $before.namespace == "BMH/Backups" and $before.dimensions.Environment == $environment
      else false end)))
))
