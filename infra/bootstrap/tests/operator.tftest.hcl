# All tests use provider mocks; no AWS identities or policies are changed.
mock_provider "aws" {
  override_during = plan
  mock_resource "aws_s3_bucket" { defaults = { arn = "arn:aws:s3:::synthetic-state" } }
  mock_resource "aws_iam_policy" { defaults = { arn = "arn:aws:iam::000000000000:policy/synthetic-policy" } }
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
  github_repository           = "example/app"
  provisioning = {
    staging = {
      host_policy_name    = "BMH-Staging-ParameterStore-Policy"
      backup_policy_name  = "BMH-Staging-S3Backup-Policy"
      restore_policy_name = "BMH-Staging-S3Restore-Policy"
      sns_topic_name      = "bmh-staging-backup-alerts"
      alarm_name_prefix   = "bmh-staging-backup"
      dns_record          = { zone_id = "ZSYNTHETIC", name = "staging.example.test" }
    }
  }
}
run "operator_disabled_by_default" {
  command = plan
  assert {
    condition     = length(aws_iam_role.operator) == 0 && length(aws_iam_role_policy.operator_security) == 0
    error_message = "No operator access may be created without an explicit existing user."
  }
}
run "operator_trust_and_security_scopes" {
  command = plan
  variables { operator_user_arn = "arn:aws:iam::000000000000:user/synthetic-operator" }
  assert {
    condition     = jsondecode(aws_iam_role.operator[0].assume_role_policy).Statement[0].Principal.AWS == var.operator_user_arn && jsondecode(aws_iam_role.operator[0].assume_role_policy).Statement[0].Condition.Bool["aws:MultiFactorAuthPresent"] == "true" && aws_iam_role.operator[0].max_session_duration == 3600
    error_message = "Only the exact existing user, authenticated with MFA, may assume a one-hour operator session."
  }
  assert {
    condition     = aws_iam_role_policy_attachment.operator_infrastructure[0].policy_arn == aws_iam_policy.infrastructure["staging"].arn && aws_iam_role_policy_attachment.operator_identities[0].policy_arn == aws_iam_policy.identities["staging"].arn && aws_iam_role_policy.operator_dns[0].policy == aws_iam_role_policy.dns["staging"].policy
    error_message = "Human access must reuse the reviewed staging scopes, without granting application secrets or certificate-cache access."
  }
  assert {
    condition     = jsondecode(aws_iam_role_policy.operator_security[0].policy).Statement[0].Effect == "Deny" && contains(jsondecode(aws_iam_role_policy.operator_security[0].policy).Statement[0].Resource, "arn:aws:iam::000000000000:role/bmh-infra-staging") && contains(jsondecode(aws_iam_role_policy.operator_security[0].policy).Statement[0].Resource, "arn:aws:iam::000000000000:role/gha-staging-plan") && contains(jsondecode(aws_iam_role_policy.operator_security[0].policy).Statement[0].Resource, "arn:aws:iam::000000000000:role/gha-staging-apply") && contains(jsondecode(aws_iam_role_policy.operator_security[0].policy).Statement[0].Resource, "arn:aws:iam::000000000000:policy/bmh-staging-app-boundary")
    error_message = "The operator must not change its own role or the staging security boundaries."
  }
  assert {
    condition     = alltrue([for statement in jsondecode(aws_iam_policy.identities["staging"].policy).Statement : alltrue([for resource in flatten([statement.Resource]) : !strcontains(resource, "bmh-github-staging") && !strcontains(resource, "bmh-infra-staging")])])
    error_message = "Runtime policy management must not allow editing the policies attached to the operator or pipeline roles."
  }
}
run "reject_cross_account_operator" {
  command = plan
  variables { operator_user_arn = "arn:aws:iam::111111111111:user/synthetic-operator" }
  expect_failures = [var.operator_user_arn]
}
run "reject_wildcard_operator" {
  command = plan
  variables { operator_user_arn = "arn:aws:iam::000000000000:user/*" }
  expect_failures = [var.operator_user_arn]
}
run "reject_operator_without_staging_foundation" {
  command = plan
  variables {
    operator_user_arn = "arn:aws:iam::000000000000:user/synthetic-operator"
    provisioning      = {}
  }
  expect_failures = [var.operator_user_arn]
}
