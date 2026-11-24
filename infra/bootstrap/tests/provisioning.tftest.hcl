# Mocked plans only: these checks never call AWS or change IAM.
mock_provider "aws" {
  override_during = plan
  mock_resource "aws_iam_policy" { defaults = { arn = "arn:aws:iam::000000000000:policy/synthetic-boundary" } }
  mock_resource "aws_s3_bucket" { defaults = { arn = "arn:aws:s3:::synthetic-state" } }
  mock_resource "aws_lightsail_static_ip" { defaults = { arn = "arn:aws:lightsail:us-east-1:000000000000:StaticIp/synthetic-staging-id" } }
}
# Mock providers cannot import, so the adopted addresses stand in as an existing resource.
override_resource {
  target = aws_lightsail_static_ip.environment["staging"]
  values = { arn = "arn:aws:lightsail:us-east-1:000000000000:StaticIp/synthetic-staging", ip_address = "203.0.113.20" }
}
override_resource {
  target = aws_lightsail_static_ip.environment["prod"]
  values = { arn = "arn:aws:lightsail:us-east-1:000000000000:StaticIp/synthetic-prod", ip_address = "203.0.113.30" }
}
variables {
  # Test defaults override ignored operator inputs in local checkouts.
  operator_user_arn           = null
  operator_environments       = []
  create_github_oidc_provider = false
  github_owner_id             = null
  github_repository_id        = null
  aws_region                  = "us-east-1"
  ssm_region                  = "sa-east-1"
  aws_account_id              = "000000000000"
  github_repository           = "synthetic-owner/synthetic-repo"
  environments                = ["staging"]
  environments_directory      = "tests/fixtures/dns_synthetic_staging"
}

run "staging_provisioning_is_scoped" {
  command = plan
  assert {
    condition     = aws_iam_role.infra_plan["staging"].name == "bmh-staging-plan" && aws_iam_role.infra_apply["staging"].name == "bmh-staging-apply" && jsondecode(aws_iam_role.infra_apply["staging"].assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:sub"] == "repo:synthetic-owner/synthetic-repo:environment:staging"
    error_message = "The apply role must trust only the staging GitHub Environment, with distinct plan and apply identities."
  }
  assert {
    condition     = contains(jsondecode(aws_iam_role_policy.infra_plan["staging"].policy).Statement[1].Action, "s3:PutObject") && alltrue([for statement in jsondecode(aws_iam_role_policy.infra_plan["staging"].policy).Statement : !contains(flatten([statement.Action]), "lightsail:CreateInstances") && !contains(flatten([statement.Action]), "lightsail:DeleteInstance")])
    error_message = "Planning access may write only the S3 state lock and must not change infrastructure."
  }
  assert {
    condition     = jsondecode(aws_iam_role_policy.dns["staging"].policy).Statement[1].Resource == "arn:aws:route53:::hostedzone/ZSYNTHETIC" && jsondecode(aws_iam_role_policy.dns["staging"].policy).Statement[1].Condition["ForAllValues:StringEquals"]["route53:ChangeResourceRecordSetsNormalizedRecordNames"] == ["staging.example.test"] && jsondecode(aws_iam_role_policy.dns["staging"].policy).Statement[1].Condition["ForAllValues:StringEquals"]["route53:ChangeResourceRecordSetsRecordTypes"] == ["A"]
    error_message = "DNS changes must be restricted to the staging A record in the existing zone."
  }
  assert {
    condition     = length(aws_iam_policy.infrastructure["staging"].policy) <= 6144 && length(aws_iam_policy.restore["staging"].policy) <= 6144 && length(aws_iam_policy.server["staging"].policy) <= 6144 && length(aws_iam_policy.email["staging"].policy) <= 6144
    error_message = "Provisioning policies must fit IAM's managed policy size limit."
  }
  assert {
    condition     = one([for s in jsondecode(aws_iam_policy.infrastructure["staging"].policy).Statement : s.Resource if s.Sid == "WriteEnvironmentState"]) == "arn:aws:s3:::synthetic-state/bmh/staging/terraform.tfstate" && one([for s in jsondecode(aws_iam_policy.infrastructure["staging"].policy).Statement : s.Resource if s.Sid == "ManageEnvironmentStateLock"]) == "arn:aws:s3:::synthetic-state/bmh/staging/terraform.tfstate.tflock"
    error_message = "State writes and lock deletion must target only this environment."
  }
  assert {
    condition     = alltrue([for s in jsondecode(aws_iam_policy.infrastructure["staging"].policy).Statement : !contains(try(tolist(s.Action), [s.Action]), "s3:DeleteObject") || s.Sid == "ManageEnvironmentStateLock"])
    error_message = "Only the lock file may be deleted; never the state or backup objects."
  }
  assert {
    condition     = length(aws_lightsail_static_ip.environment) == 0 && !strcontains(aws_iam_policy.infrastructure["staging"].policy, "StaticIp/") && contains(one([for s in jsondecode(aws_iam_policy.infrastructure["staging"].policy).Statement : s.Action if s.Sid == "ConfigureEnvironmentInstance"]), "lightsail:DeleteInstance")
    error_message = "Staging must allocate no static IP and get only tag-scoped instance deletion."
  }
  assert {
    condition     = one([for s in jsondecode(aws_iam_policy.infrastructure["staging"].policy).Statement : s.Condition.StringEquals["aws:ResourceTag/Environment"] if s.Sid == "TagEnvironmentInstance"]) == "staging" && !strcontains(aws_iam_policy.infrastructure["staging"].policy, "lightsail:UntagResource")
    error_message = "A staging role must not relabel or claim another environment's instance."
  }
  assert {
    condition     = !strcontains(aws_iam_policy.infrastructure["staging"].policy, "iam:") && !strcontains(aws_iam_role_policy.infra_plan["staging"].policy, "iam:")
    error_message = "The pipeline roles must hold no IAM permission: service users and policies belong to bootstrap."
  }
}
run "person_owned_parameters_are_read_only_and_environment_scoped" {
  command = plan
  assert {
    condition     = one([for s in jsondecode(aws_iam_policy.infrastructure["staging"].policy).Statement : s if s.Sid == "ReadPersonOwnedParameters"]) == { Sid = "ReadPersonOwnedParameters", Effect = "Allow", Action = ["ssm:GetParameter"], Resource = ["arn:aws:ssm:sa-east-1:000000000000:parameter/bmh/backup/staging/alert-recipient", "arn:aws:ssm:sa-east-1:000000000000:parameter/bmh/staging/allowed-cidrs"] }
    error_message = "The apply role may only read its own environment's alert recipient and, with synthetic data, its allow-list."
  }
  assert {
    condition     = !strcontains(one([for s in jsondecode(aws_iam_policy.infrastructure["staging"].policy).Statement : jsonencode(s) if s.Sid == "ManageEnvironmentMetadata"]), "allowed-cidrs")
    error_message = "No pipeline role may write the allow-list: a person owns it."
  }
  assert {
    condition     = contains(one([for s in jsondecode(aws_iam_role_policy.infra_plan["staging"].policy).Statement : s.Resource if s.Sid == "ReadEnvironmentParameters"]), "arn:aws:ssm:sa-east-1:000000000000:parameter/bmh/backup/staging/alert-recipient") && contains(one([for s in jsondecode(aws_iam_role_policy.infra_plan["staging"].policy).Statement : s.Resource if s.Sid == "ReadEnvironmentParameters"]), "arn:aws:ssm:sa-east-1:000000000000:parameter/bmh/staging/allowed-cidrs") && !contains(flatten([for s in jsondecode(aws_iam_role_policy.infra_plan["staging"].policy).Statement : try(tolist(s.Action), [s.Action]) if s.Sid == "ReadEnvironmentParameters"]), "ssm:PutParameter")
    error_message = "The plan role may read, never write, the alert recipient and the allow-list."
  }
  assert {
    condition     = contains(flatten([for s in jsondecode(aws_iam_role_policy.infra_plan["staging"].policy).Statement : try(tolist(s.Action), [s.Action]) if s.Sid == "ReadParameterList"]), "ssm:DescribeParameters")
    error_message = "The plan role lists parameter names and types: that is how the preflight finds missing hand-made parameters."
  }
}
run "plan_role_reads_every_setting_terraform_refreshes" {
  command = plan
  assert {
    condition     = contains(one([for s in jsondecode(aws_iam_role_policy.infra_plan["staging"].policy).Statement : s.Action if s.Sid == "ReadEnvironmentBucketSettings"]), "s3:ListBucket") && contains(one([for s in jsondecode(aws_iam_role_policy.infra_plan["staging"].policy).Statement : s.Action if s.Sid == "ReadEnvironmentBucketSettings"]), "s3:GetEncryptionConfiguration") && contains(one([for s in jsondecode(aws_iam_role_policy.infra_plan["staging"].policy).Statement : s.Action if s.Sid == "ReadEnvironmentBucketSettings"]), "s3:GetLifecycleConfiguration")
    error_message = "The plan role needs ListBucket, GetEncryptionConfiguration and GetLifecycleConfiguration on the backup bucket: without them a refresh reports the bucket as deleted."
  }
  assert {
    condition     = one([for s in jsondecode(aws_iam_role_policy.infra_plan["staging"].policy).Statement : s.Resource if s.Sid == "ReadEnvironmentInstances"]) == "*" && one([for s in jsondecode(aws_iam_policy.infrastructure["staging"].policy).Statement : s.Resource if s.Sid == "InspectLightsail"]) == "*"
    error_message = "Lightsail checks GetInstance and GetInstancePortStates against the wildcard resource, so only these two reads use Resource *, limited by region."
  }
  assert {
    condition     = alltrue([for s in jsondecode(aws_iam_policy.infrastructure["staging"].policy).Statement : s.Resource != "*" && s.Condition.StringEquals["aws:ResourceTag/Project"] == "BMH" if s.Sid == "ConfigureEnvironmentInstance"]) && contains(one([for s in jsondecode(aws_iam_policy.infrastructure["staging"].policy).Statement : s.Action if s.Sid == "ConfigureEnvironmentInstance"]), "lightsail:CloseInstancePublicPorts")
    error_message = "Changing an instance's ports, which includes closing the old rules when the firewall is replaced, stays limited to instances tagged for this project and environment."
  }
}
run "service_policies_are_static_least_privilege" {
  command = plan
  assert {
    condition     = length(aws_iam_user.service) == 3 && length(aws_iam_user_policy_attachment.restore) == 1 && length(aws_iam_user_policy_attachment.server) == 1 && length(aws_iam_user_policy_attachment.email) == 1 && alltrue([for user in aws_iam_user.service : user.permissions_boundary == null])
    error_message = "Each service user gets exactly one bootstrap-owned policy and no permission boundary."
  }
  assert {
    condition     = jsondecode(aws_iam_policy.restore["staging"].policy).Statement[0].Action == "s3:GetObject" && jsondecode(aws_iam_policy.restore["staging"].policy).Statement[1].Condition.StringLike["s3:prefix"] == ["mysql/*"] && !strcontains(aws_iam_policy.restore["staging"].policy, "s3:PutObject")
    error_message = "The restore operator must stay read-only and prefix-restricted."
  }
  assert {
    condition     = [for s in jsondecode(aws_iam_policy.server["staging"].policy).Statement : s.Sid] == ["S3BackupUpload", "PublishBackupHealth", "PublishApplicationLogs", "SendServerAlerts"] && toset(jsondecode(aws_iam_policy.server["staging"].policy).Statement[0].Action) == toset(["s3:PutObject", "s3:AbortMultipartUpload"]) && jsondecode(aws_iam_policy.server["staging"].policy).Statement[0].Resource == "arn:aws:s3:::bmh-staging-backups-000000000000-us-east-1/mysql/*"
    error_message = "The server identity uploads backups only under mysql/, publishes the metric and writes logs."
  }
  assert {
    condition     = !strcontains(aws_iam_policy.server["staging"].policy, "ssm:") && !strcontains(aws_iam_policy.server["staging"].policy, "s3:Get") && !strcontains(aws_iam_policy.server["staging"].policy, "s3:List") && !strcontains(aws_iam_policy.server["staging"].policy, "s3:Delete") && alltrue([for arn in jsondecode(aws_iam_policy.server["staging"].policy).Statement[2].Resource : startswith(arn, "arn:aws:logs:us-east-1:000000000000:log-group:/bmh/staging/")])
    error_message = "The server identity cannot read parameters or read, list or delete S3, and its logs stay in this environment."
  }
  assert {
    condition     = jsondecode(aws_iam_policy.email["staging"].policy).Statement[0].Action == "ses:SendRawEmail" && jsondecode(aws_iam_policy.email["staging"].policy).Statement[0].Condition.StringEquals["aws:RequestedRegion"] == "sa-east-1"
    error_message = "The email identity may only send raw email (what SMTP uses), in the SES region."
  }
}
run "production_provisioning_has_separate_state" {
  command = plan
  variables {
    environments           = ["prod"]
    environments_directory = "tests/fixtures/static_ip_prod"
  }
  assert {
    condition     = strcontains(aws_iam_policy.infrastructure["prod"].policy, "bmh/prod/terraform.tfstate") && !strcontains(aws_iam_policy.infrastructure["prod"].policy, "/staging/") && !strcontains(aws_iam_policy.server["prod"].policy, "/staging/")
    error_message = "Production must have separate state, parameters, logs, bucket and identities."
  }
}
run "production_has_no_instance_deletion_grant" {
  command = plan
  variables {
    environments           = ["prod"]
    environments_directory = "tests/fixtures/static_ip_production"
  }
  assert {
    condition     = length(aws_lightsail_static_ip.environment) == 1 && !strcontains(aws_iam_policy.infrastructure["prod"].policy, "lightsail:DeleteInstance")
    error_message = "An environment without synthetic data may not delete its tagged instance; production keeps its protected static IP."
  }
  assert {
    condition     = !strcontains(aws_iam_policy.infrastructure["prod"].policy, "allowed-cidrs") && strcontains(aws_iam_policy.infrastructure["prod"].policy, "backup/prod/alert-recipient")
    error_message = "An environment without synthetic data has no allow-list to read, but still reads its alert recipient."
  }
}
run "synthetic_data_not_the_environment_name_grants_deletion_and_the_allow_list" {
  command = plan
  variables {
    environments           = ["prod"]
    environments_directory = "tests/fixtures/synthetic_prod"
  }
  assert {
    condition     = contains(one([for s in jsondecode(aws_iam_policy.infrastructure["prod"].policy).Statement : s.Action if s.Sid == "ConfigureEnvironmentInstance"]), "lightsail:DeleteInstance")
    error_message = "synthetic_data = true must grant instance deletion whatever the environment is called."
  }
  assert {
    condition     = strcontains(aws_iam_policy.infrastructure["prod"].policy, "parameter/bmh/prod/allowed-cidrs")
    error_message = "synthetic_data = true must let the apply role read the allow-list whatever the environment is called."
  }
}
run "production_without_static_ip_has_no_address_permission_or_dns" {
  command = plan
  variables {
    environments = ["prod"]
  }
  assert {
    condition     = length(aws_lightsail_static_ip.environment) == 0 && !strcontains(aws_iam_policy.infrastructure["prod"].policy, "StaticIp/") && !strcontains(aws_iam_policy.infrastructure["prod"].policy, "AttachStaticIp") && !strcontains(aws_iam_policy.infrastructure["prod"].policy, "DetachStaticIp") && !strcontains(aws_iam_policy.infrastructure["prod"].policy, "lightsail:DeleteInstance")
    error_message = "Without a static IP the prod roles hold no permission on any static IP and cannot delete the instance."
  }
  assert {
    condition     = length(aws_iam_role_policy.dns) == 0
    error_message = "Without a DNS record there is no DNS policy."
  }
}
run "production_with_static_ip_gets_address_permissions" {
  command = plan
  variables {
    environments           = ["prod"]
    environments_directory = "tests/fixtures/static_ip_prod"
  }
  assert {
    condition     = contains(one([for s in jsondecode(aws_iam_policy.infrastructure["prod"].policy).Statement : s.Action if s.Sid == "AttachEnvironmentAddress"]), "lightsail:DetachStaticIp") && contains(one([for s in jsondecode(aws_iam_policy.infrastructure["prod"].policy).Statement : s.Action if s.Sid == "ConfigureEnvironmentInstance"]), "lightsail:AttachStaticIp")
    error_message = "A configured static IP gives its apply role attach and detach on that address."
  }
}
run "reject_provisioning_without_a_repository" {
  command = plan
  variables {
    github_repository = null
    environments      = ["staging"]
  }
  expect_failures = [var.environments]
}
run "the_existing_static_ip_is_adopted_not_allocated" {
  command = plan
  variables {
    environments           = ["prod"]
    environments_directory = "tests/fixtures/static_ip_prod"
  }
  assert {
    condition     = aws_lightsail_static_ip.environment["prod"].name == "synthetic-prod"
    error_message = "The production static IP must be the named, existing one."
  }
}

run "names_follow_the_convention" {
  command = plan
  assert {
    condition     = aws_iam_policy.restore["staging"].name == "bmh-staging-restore-policy" && aws_iam_policy.server["staging"].name == "bmh-staging-server-policy" && aws_iam_policy.email["staging"].name == "bmh-staging-email-policy"
    error_message = "Service policies must be named bmh-<env>-<purpose>-policy."
  }
  assert {
    condition     = strcontains(aws_iam_policy.infrastructure["staging"].policy, "arn:aws:s3:::bmh-staging-backups-000000000000-us-east-1") && strcontains(aws_iam_policy.infrastructure["staging"].policy, ":bmh-staging-backup-alerts") && strcontains(aws_iam_policy.infrastructure["staging"].policy, "alarm:bmh-staging-backup-health")
    error_message = "The bucket, alert topic and alarms must be named bmh-<env>-<purpose>."
  }
  assert {
    condition     = alltrue([for user in aws_iam_user.service : startswith(user.name, "bmh-") && endswith(user.name, "-staging")])
    error_message = "Service users keep the bmh-<purpose>-<env> form."
  }
}

run "reject_wildcard_static_ip_name" {
  command = plan
  variables {
    environments_directory = "tests/fixtures/wildcard_static_ip"
  }
  expect_failures = [output.environments]
}

run "reject_environment_names_that_cannot_be_aws_names" {
  command = plan
  variables { environments = ["Staging_1"] }
  expect_failures = [var.environments]
}

run "reject_a_static_ip_shared_by_two_environments" {
  command = plan
  variables {
    environments           = ["staging", "prod"]
    environments_directory = "tests/fixtures/shared_static_ip"
  }
  expect_failures = [output.environments]
}

run "reject_a_dns_record_shared_by_two_environments" {
  command = plan
  variables {
    environments           = ["staging", "prod"]
    environments_directory = "tests/fixtures/shared_dns"
  }
  expect_failures = [output.environments]
}

run "reject_an_invalid_dns_record" {
  command = plan
  variables { environments_directory = "tests/fixtures/invalid_dns" }
  expect_failures = [output.environments]
}

run "an_environment_without_a_values_file_resolves_to_the_defaults" {
  command = plan
  variables { environments = ["prod"] }
  assert {
    condition     = output.environments == { prod = { static_ip_name = null, dns_record = null, synthetic_data = false } }
    error_message = "With no terraform.tfvars.json an environment has no static IP, no DNS record and no synthetic data."
  }
}

run "the_values_file_alone_decides_the_dns_policy" {
  command = plan
  variables { environments_directory = "tests/fixtures/dns_staging" }
  assert {
    condition     = toset(keys(aws_iam_role_policy.dns)) == toset(["staging"]) && jsondecode(aws_iam_role_policy.dns["staging"].policy).Statement[1].Resource == "arn:aws:route53:::hostedzone/ZSYNTHETIC"
    error_message = "A dns_record in the environment's values file produces its DNS policy."
  }
}
