# Mocked plans only: these checks never call AWS or change IAM.
mock_provider "aws" {
  override_during = plan
  mock_resource "aws_iam_policy" { defaults = { arn = "arn:aws:iam::000000000000:policy/synthetic-boundary" } }
  mock_resource "aws_s3_bucket" { defaults = { arn = "arn:aws:s3:::synthetic-state" } }
  mock_resource "aws_lightsail_static_ip" { defaults = { arn = "arn:aws:lightsail:us-east-1:000000000000:StaticIp/synthetic-staging-id" } }
}
variables {
  # Test defaults override ignored operator inputs in local checkouts.
  operator_user_arn           = null
  enable_credential_setup     = false
  create_github_oidc_provider = false
  github_environments         = ["staging"]
  github_owner_id             = null
  github_repository_id        = null
  aws_region                  = "us-east-1"
  ssm_region                  = "sa-east-1"
  aws_account_id              = "000000000000"
  github_repository           = "synthetic-owner/synthetic-repo"
  provisioning = {
    staging = {
      dns_record          = { zone_id = "ZSYNTHETIC", name = "staging.example.test" }
      static_ip_name      = "synthetic-staging"
      host_policy_name    = "BMH-Staging-ParameterStore-Policy"
      backup_policy_name  = "BMH-Staging-S3Backup-Policy"
      restore_policy_name = "BMH-Staging-S3Restore-Policy"
      backup_bucket_name  = "synthetic-staging-backups"
      sns_topic_name      = "synthetic-staging-alerts"
      alarm_name_prefix   = "synthetic-staging-backup"
    }
  }
}

run "staging_provisioning_is_scoped" {
  command = plan
  assert {
    condition     = aws_iam_role.infra_plan["staging"].name == "gha-staging-plan" && aws_iam_role.infra_apply["staging"].name == "gha-staging-apply" && jsondecode(aws_iam_role.infra_apply["staging"].assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:sub"] == "repo:synthetic-owner/synthetic-repo:environment:staging"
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
    condition     = jsondecode(aws_iam_role_policy.staging_certificates["staging"].policy).Statement[0].Resource == "arn:aws:s3:::synthetic-state/bmh/staging/certificates/staging.example.test.tar.gz" && jsondecode(aws_iam_role_policy.staging_certificates["staging"].policy).Statement[1].Condition.StringEquals["s3:prefix"] == "bmh/staging/certificates/staging.example.test.tar.gz" && one(aws_s3_bucket_lifecycle_configuration.certificates.rule).filter[0].prefix == "bmh/staging/certificates/"
    error_message = "Certificate access and retention must not include production certificates or Terraform state."
  }
  assert {
    condition     = length(aws_iam_policy.infrastructure["staging"].policy) <= 6144 && length(aws_iam_policy.identities["staging"].policy) <= 6144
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
    condition     = length([for s in jsondecode(aws_iam_policy.identities["staging"].policy).Statement : s if startswith(s.Sid, "Attach")]) == 3 && alltrue([for s in jsondecode(aws_iam_policy.identities["staging"].policy).Statement : try(s.Condition.ArnEquals["iam:PermissionsBoundary"] != "" && startswith(s.Condition.ArnEquals["iam:PolicyARN"], "arn:aws:iam::000000000000:policy/BMH-Staging-"), false) if startswith(s.Sid, "Attach")])
    error_message = "Policy attachment requires the correct boundary and its user-specific policy."
  }
  assert {
    condition     = alltrue([for action in ["iam:PassRole", "iam:PutRolePolicy", "iam:AttachRolePolicy", "iam:UpdateAssumeRolePolicy", "iam:DeleteUserPermissionsBoundary", "iam:PutUserPolicy", "iam:CreateRole", "iam:CreateLoginProfile", "iam:CreateUser", "iam:DeleteUser", "iam:PutUserPermissionsBoundary"] : !strcontains(aws_iam_policy.identities["staging"].policy, action)])
    error_message = "Runtime IAM management must not grant role changes, boundary removal or console access."
  }
}
run "runtime_boundaries_preserve_separation" {
  command = plan
  assert {
    condition     = alltrue([for key, user in aws_iam_user.runtime : user.permissions_boundary == aws_iam_policy.runtime_boundary[key].arn])
    error_message = "Bootstrap must bound every runtime user before provisioning policy access is granted."
  }
  assert {
    condition     = length(aws_iam_policy.runtime_boundary) == 3 && !strcontains(aws_iam_policy.runtime_boundary["staging-app"].policy, "s3:") && !strcontains(aws_iam_policy.runtime_boundary["staging-backup"].policy, "s3:GetObject") && !strcontains(aws_iam_policy.runtime_boundary["staging-restore"].policy, "s3:PutObject")
    error_message = "The host, backup writer and restore operator must keep separate permission ceilings."
  }
  assert {
    condition     = jsondecode(aws_iam_policy.runtime_boundary["staging-backup"].policy).Statement[0].Resource == "arn:aws:s3:::synthetic-staging-backups/mysql/*" && jsondecode(aws_iam_policy.runtime_boundary["staging-restore"].policy).Statement[1].Condition.StringLike["s3:prefix"] == ["mysql/*"]
    error_message = "Writer/restore ceilings must be restricted to this bucket's mysql/ prefix."
  }
  assert {
    condition     = alltrue(flatten([for s in jsondecode(aws_iam_policy.identities["staging"].policy).Statement : [for arn in s.Resource : startswith(arn, "arn:aws:iam::000000000000:policy/BMH-Staging-")] if s.Sid == "ManageRuntimePolicies"]))
    error_message = "Runtime policy editing must not include the protected boundary ARN."
  }
}
run "production_provisioning_has_separate_state" {
  command = plan
  variables {
    github_environments = ["staging", "prod"]
    provisioning = {
      prod = {
        static_ip_name      = "synthetic-prod"
        host_policy_name    = "BMH-ParameterStore-Policy"
        backup_policy_name  = "BMH-S3Backup-Policy"
        restore_policy_name = "BMH-S3Restore-Policy"
        backup_bucket_name  = "synthetic-prod-backups"
        sns_topic_name      = "synthetic-prod-alerts"
        alarm_name_prefix   = "synthetic-prod-backup"
      }
    }
  }
  assert {
    condition     = strcontains(aws_iam_policy.infrastructure["prod"].policy, "bmh/production/terraform.tfstate") && !strcontains(aws_iam_policy.infrastructure["prod"].policy, "/staging/") && !strcontains(aws_iam_policy.identities["prod"].policy, "user/bmh-app-staging")
    error_message = "Production must have separate state, parameters, logs, bucket and identities."
  }
}
run "production_has_no_instance_deletion_grant" {
  command = plan
  variables {
    github_environments = ["prod"]
    provisioning = {
      prod = {
        static_ip_name      = "synthetic-production"
        host_policy_name    = "BMH-Production-ParameterStore-Policy"
        backup_policy_name  = "BMH-Production-S3Backup-Policy"
        restore_policy_name = "BMH-Production-S3Restore-Policy"
        sns_topic_name      = "synthetic-production-alerts"
        alarm_name_prefix   = "synthetic-production-backup"
      }
    }
  }
  assert {
    condition     = length(aws_lightsail_static_ip.environment) == 1 && !strcontains(aws_iam_policy.infrastructure["prod"].policy, "lightsail:DeleteInstance")
    error_message = "Only staging may delete its tagged instance; production keeps its protected static IP."
  }
}
run "reject_provisioning_without_matching_role" {
  command = plan
  variables { github_environments = [] }
  expect_failures = [var.provisioning]
}
run "reject_policy_name_wildcards" {
  command = plan
  variables {
    provisioning = {
      staging = {
        static_ip_name      = "synthetic-staging"
        host_policy_name    = "BMH-*"
        backup_policy_name  = "BMH-Backup"
        restore_policy_name = "BMH-Restore"
        sns_topic_name      = "synthetic-alerts"
        alarm_name_prefix   = "synthetic-backup"
      }
    }
  }
  expect_failures = [var.provisioning]
}

run "optional_backups_do_not_create_operator_identities" {
  command = plan
  variables {
    provisioning = {
      staging = {
        static_ip_name      = "synthetic-staging"
        host_policy_name    = "BMH-Staging-ParameterStore-Policy"
        backup_policy_name  = "BMH-Staging-S3Backup-Policy"
        restore_policy_name = "BMH-Staging-S3Restore-Policy"
        sns_topic_name      = "synthetic-staging-alerts"
        alarm_name_prefix   = "synthetic-staging-backup"
      }
    }
  }
  assert {
    condition     = length(aws_iam_user.runtime) == 1 && length(aws_iam_policy.runtime_boundary) == 1 && !strcontains(aws_iam_policy.infrastructure["staging"].policy, "ManageBackupBucket")
    error_message = "Without a backup bucket only the host identity is needed; no backup S3 grants."
  }
}
run "reject_shared_environment_bucket" {
  command = plan
  variables {
    github_environments = ["staging", "prod"]
    provisioning = {
      staging = {
        static_ip_name      = "synthetic-staging"
        host_policy_name    = "BMH-Staging-App"
        backup_policy_name  = "BMH-Staging-Backup"
        restore_policy_name = "BMH-Staging-Restore"
        backup_bucket_name  = "synthetic-shared-backups"
        sns_topic_name      = "synthetic-staging-alerts"
        alarm_name_prefix   = "synthetic-staging-backup"
      }
      prod = {
        static_ip_name      = "synthetic-prod"
        host_policy_name    = "BMH-Prod-App"
        backup_policy_name  = "BMH-Prod-Backup"
        restore_policy_name = "BMH-Prod-Restore"
        backup_bucket_name  = "synthetic-shared-backups"
        sns_topic_name      = "synthetic-prod-alerts"
        alarm_name_prefix   = "synthetic-prod-backup"
      }
    }
  }
  expect_failures = [var.provisioning]
}
