# All tests use provider mocks; no AWS identities or policies are changed.
mock_provider "aws" {
  override_during = plan
  mock_resource "aws_s3_bucket" { defaults = { arn = "arn:aws:s3:::synthetic-state" } }
  mock_resource "aws_iam_policy" { defaults = { arn = "arn:aws:iam::000000000000:policy/synthetic-policy" } }
}
variables {
  # Test defaults override ignored operator inputs in local checkouts.
  operator_user_arn           = null
  operator_environments       = []
  create_github_oidc_provider = false
  github_owner_id             = "123"
  github_repository_id        = "456"
  aws_region                  = "us-east-1"
  ssm_region                  = "sa-east-1"
  aws_account_id              = "000000000000"
  github_repository           = "example/app"
  environments = {
    staging = { dns_record = { zone_id = "ZSYNTHETIC", name = "staging.example.test" } }
    prod    = {}
  }
}
run "operator_disabled_by_default" {
  command = plan
  assert {
    condition     = length(aws_iam_role.operator) == 0 && length(aws_iam_role_policy.operator_security) == 0 && length(aws_iam_role_policy.operator_dns) == 0
    error_message = "No operator access may be created without an explicit existing user."
  }
}
run "operator_trust_and_security_scopes" {
  command = plan
  variables {
    operator_user_arn     = "arn:aws:iam::000000000000:user/synthetic-operator"
    operator_environments = ["staging"]
  }
  assert {
    condition     = jsondecode(aws_iam_role.operator["staging"].assume_role_policy).Statement[0].Principal.AWS == var.operator_user_arn && jsondecode(aws_iam_role.operator["staging"].assume_role_policy).Statement[0].Condition.Bool["aws:MultiFactorAuthPresent"] == "true" && aws_iam_role.operator["staging"].max_session_duration == 3600
    error_message = "Only the exact existing user, authenticated with MFA, may assume a one-hour operator session."
  }
  assert {
    condition     = aws_iam_role_policy_attachment.operator_infrastructure["staging"].policy_arn == aws_iam_policy.infrastructure["staging"].arn && aws_iam_role_policy.operator_dns["staging"].policy == aws_iam_role_policy.dns["staging"].policy
    error_message = "Human access must reuse the reviewed staging scopes, without granting application secrets."
  }
  assert {
    condition     = jsondecode(aws_iam_role_policy.operator_security["staging"].policy).Statement[0].Effect == "Deny" && contains(jsondecode(aws_iam_role_policy.operator_security["staging"].policy).Statement[0].Resource, "arn:aws:iam::000000000000:role/bmh-infra-staging") && contains(jsondecode(aws_iam_role_policy.operator_security["staging"].policy).Statement[0].Resource, "arn:aws:iam::000000000000:role/bmh-staging-plan") && contains(jsondecode(aws_iam_role_policy.operator_security["staging"].policy).Statement[0].Resource, "arn:aws:iam::000000000000:role/bmh-staging-apply") && contains(jsondecode(aws_iam_role_policy.operator_security["staging"].policy).Statement[0].Resource, "arn:aws:iam::000000000000:policy/bmh-staging-restore-policy") && contains(jsondecode(aws_iam_role_policy.operator_security["staging"].policy).Statement[0].Resource, "arn:aws:iam::000000000000:policy/bmh-staging-server-policy") && contains(jsondecode(aws_iam_role_policy.operator_security["staging"].policy).Statement[0].Resource, "arn:aws:iam::000000000000:policy/bmh-staging-email-policy")
    error_message = "The operator must not change its own role, the pipeline roles or the service policies."
  }
}
run "operator_exists_only_for_listed_environments" {
  command = plan
  variables {
    operator_user_arn     = "arn:aws:iam::000000000000:user/synthetic-operator"
    operator_environments = ["staging"]
  }
  assert {
    condition     = toset(keys(aws_iam_role.operator)) == toset(["staging"]) && aws_iam_role.operator["staging"].name == "bmh-infra-staging" && aws_iam_role_policy.operator_dns["staging"].name == "bmh-staging-dns" && !can(aws_iam_role.operator["prod"])
    error_message = "Prod gets no operator access unless it is listed in operator_environments."
  }
  assert {
    condition     = contains(jsondecode(aws_iam_role_policy.operator_security["staging"].policy).Statement[0].Resource, "arn:aws:iam::000000000000:role/bmh-prod-apply") && contains(jsondecode(aws_iam_role_policy.operator_security["staging"].policy).Statement[0].Resource, "arn:aws:iam::000000000000:role/bmh-prod-deploy") && contains(jsondecode(aws_iam_role_policy.operator_security["staging"].policy).Statement[0].Resource, "arn:aws:iam::000000000000:policy/bmh-prod-infrastructure") && contains(jsondecode(aws_iam_role_policy.operator_security["staging"].policy).Statement[0].Resource, "arn:aws:iam::000000000000:policy/bmh-prod-server-policy")
    error_message = "The operator must be denied every provisioned environment's pipeline roles and policies, prod included."
  }
}
run "operator_for_prod_only_when_listed_and_without_dns_statement" {
  command = plan
  variables {
    operator_user_arn     = "arn:aws:iam::000000000000:user/synthetic-operator"
    operator_environments = ["staging", "prod"]
  }
  assert {
    condition     = aws_iam_role.operator["prod"].name == "bmh-infra-prod" && length(aws_iam_role_policy.operator_dns) == 1 && contains(jsondecode(aws_iam_role_policy.operator_security["prod"].policy).Statement[0].Resource, "arn:aws:iam::000000000000:role/bmh-infra-staging")
    error_message = "A listed prod gets its own role; with no DNS record it gets no DNS policy."
  }
  assert {
    condition     = aws_iam_role_policy_attachment.operator_infrastructure["prod"].policy_arn == aws_iam_policy.infrastructure["prod"].arn && !strcontains(aws_iam_policy.infrastructure["prod"].policy, "lightsail:DeleteInstance") && !strcontains(aws_iam_policy.infrastructure["prod"].policy, "allowed-cidrs") && !strcontains(aws_iam_policy.infrastructure["staging"].policy, "lightsail:DeleteInstance") && strcontains(aws_iam_policy.infrastructure["staging"].policy, "allowed-cidrs")
    error_message = "The operator reuses each environment's infrastructure policy: only staging reads an allow-list and neither policy deletes an instance (staging's destroy grant is a separate policy on its apply role)."
  }
}
run "operator_without_arn_creates_nothing" {
  command = plan
  variables { operator_environments = ["staging"] }
  assert {
    condition     = length(aws_iam_role.operator) == 0
    error_message = "Without an operator user there are no operator roles, whatever the list says."
  }
}
run "reject_operator_environment_not_provisioned" {
  command = plan
  variables {
    operator_user_arn     = "arn:aws:iam::000000000000:user/synthetic-operator"
    operator_environments = ["qa"]
  }
  expect_failures = [var.operator_environments]
}
run "reject_cross_account_operator" {
  command = plan
  variables {
    operator_user_arn     = "arn:aws:iam::111111111111:user/synthetic-operator"
    operator_environments = ["staging"]
  }
  expect_failures = [var.operator_user_arn]
}
run "reject_wildcard_operator" {
  command = plan
  variables { operator_user_arn = "arn:aws:iam::000000000000:user/*" }
  expect_failures = [var.operator_user_arn]
}
