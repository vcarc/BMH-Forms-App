mock_provider "aws" {
  override_during = plan
  mock_resource "aws_s3_bucket" { defaults = { arn = "arn:aws:s3:::synthetic-state" } }
  mock_resource "aws_iam_openid_connect_provider" {
    defaults = { arn = "arn:aws:iam::000000000000:oidc-provider/token.actions.githubusercontent.com" }
  }
}
variables {
  # Test defaults override ignored operator inputs in local checkouts.
  operator_user_arn           = null
  operator_environments       = []
  create_github_oidc_provider = false
  github_owner_id             = "123"
  github_repository_id        = "456"
  github_repository           = null
  environments                = {}
  aws_region                  = "us-east-1"
  ssm_region                  = "sa-east-1"
  aws_account_id              = "000000000000"
}
run "github_access_disabled_by_default" {
  command = plan
  assert {
    condition     = length(aws_iam_role.infra_plan) == 0 && length(aws_iam_role.infra_apply) == 0 && length(aws_iam_openid_connect_provider.github) == 0 && length(aws_iam_policy.infrastructure) == 0 && length(aws_iam_policy.restore) == 0 && length(aws_lightsail_static_ip.environment) == 0 && length(aws_iam_role_policy.staging_destroy) == 0
    error_message = "Bootstrap must not enable GitHub access without a repository."
  }
}
run "staging_trust_and_permissions" {
  command = plan
  variables {
    github_repository = "synthetic-owner/synthetic-repo"
    environments      = { staging = {} }
  }
  assert {
    condition     = length(aws_iam_role.infra_plan) == 1 && length(aws_iam_role.infra_apply) == 1 && length(aws_iam_openid_connect_provider.github) == 0 && aws_iam_role.infra_apply["staging"].max_session_duration == 3600
    error_message = "Default GitHub access must reuse the provider and enable staging only."
  }
  assert {
    condition = tomap(jsondecode(aws_iam_role.infra_apply["staging"].assume_role_policy).Statement[0].Condition.StringEquals) == tomap({
      "token.actions.githubusercontent.com:aud"                 = "sts.amazonaws.com"
      "token.actions.githubusercontent.com:repository_id"       = "456"
      "token.actions.githubusercontent.com:repository_owner_id" = "123"
      "token.actions.githubusercontent.com:sub"                 = "repo:synthetic-owner/synthetic-repo:environment:staging"
      "token.actions.githubusercontent.com:ref"                 = "refs/heads/main"
    }) && !can(jsondecode(aws_iam_role.infra_apply["staging"].assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:job_workflow_ref"])
    error_message = "Apply must trust only the exact repository IDs, the exact staging GitHub Environment, main and the STS audience (infra.yml is not a reusable workflow, so no job_workflow_ref)."
  }
  assert {
    condition = jsondecode(aws_iam_role.infra_plan["staging"].assume_role_policy).Statement[0].Condition.StringLike["token.actions.githubusercontent.com:sub"] == ["repo:synthetic-owner/synthetic-repo:ref:refs/heads/*", "repo:synthetic-owner/synthetic-repo:pull_request"] && tomap(jsondecode(aws_iam_role.infra_plan["staging"].assume_role_policy).Statement[0].Condition.StringEquals) == tomap({
      "token.actions.githubusercontent.com:aud"                 = "sts.amazonaws.com"
      "token.actions.githubusercontent.com:repository_id"       = "456"
      "token.actions.githubusercontent.com:repository_owner_id" = "123"
    })
    error_message = "Plan must trust repository branches and pull requests of the exact repository IDs, not a GitHub Environment."
  }
  assert {
    condition     = one([for s in jsondecode(aws_iam_policy.infrastructure["staging"].policy).Statement : s if s.Sid == "WriteEnvironmentState"]).Resource == "arn:aws:s3:::synthetic-state/bmh/staging/terraform.tfstate" && one([for s in jsondecode(aws_iam_policy.infrastructure["staging"].policy).Statement : s if s.Sid == "ConfigureEnvironmentInstance"]).Condition.StringEquals["aws:ResourceTag/Environment"] == "staging"
    error_message = "Staging must not receive production state or server access."
  }
  assert {
    condition     = contains([for statement in jsondecode(aws_iam_role_policy.infra_plan["staging"].policy).Statement : statement.Sid], "ReadParameterList") && contains(flatten([for statement in jsondecode(aws_iam_role_policy.infra_plan["staging"].policy).Statement : statement.Action]), "ssm:ListTagsForResource")
    error_message = "Plan must be able to read SSM parameters and their tags, which terraform plan does."
  }
}
run "plan_role_writes_only_the_state_lock_object" {
  command = plan
  variables {
    github_repository = "synthetic-owner/synthetic-repo"
    environments      = { staging = {} }
  }
  assert {
    condition = alltrue([for statement in jsondecode(aws_iam_role_policy.infra_plan["staging"].policy).Statement :
      alltrue([for action in try(tolist(statement.Action), [statement.Action]) : !can(regex(":(Put|Delete|Create|Update|TagResource|UntagResource)", action))])
    if statement.Sid != "ManageEnvironmentStateLockOnly"]) && one([for statement in jsondecode(aws_iam_role_policy.infra_plan["staging"].policy).Statement : statement.Resource if statement.Sid == "ManageEnvironmentStateLockOnly"]) == "arn:aws:s3:::synthetic-state/bmh/staging/terraform.tfstate.tflock"
    error_message = "The plan role may write nothing except its own environment's state lock object."
  }
}
run "provider_is_created_on_request" {
  command = plan
  variables {
    github_repository           = "synthetic-owner/synthetic-repo"
    create_github_oidc_provider = true
    environments                = { staging = {} }
  }
  assert {
    condition     = length(aws_iam_openid_connect_provider.github) == 1
    error_message = "create_github_oidc_provider must create the provider."
  }
}
run "reject_missing_repository_ids" {
  command = plan
  variables {
    github_repository    = "synthetic-owner/synthetic-repo"
    github_repository_id = null
    environments         = { staging = {} }
  }
  expect_failures = [var.github_repository]
}
run "only_authorized_actors_start_prod" {
  command = plan
  variables {
    github_repository = "synthetic-owner/synthetic-repo"
    environments      = { staging = {}, prod = { authorized_actor_ids = ["900", "100"] } }
  }
  assert {
    condition     = jsondecode(aws_iam_role.infra_apply["prod"].assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:actor_id"] == ["100", "900"] && jsondecode(aws_iam_role.deploy["prod"].assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:actor_id"] == ["100", "900"]
    error_message = "Prod apply and deploy must require an authorized actor ID."
  }
  assert {
    condition     = !can(jsondecode(aws_iam_role.infra_apply["staging"].assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:actor_id"]) && !can(jsondecode(aws_iam_role.infra_plan["prod"].assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:actor_id"])
    error_message = "Staging and every plan role must not be limited to actors (pull requests and automatic deploys are started by others)."
  }
}
run "reject_non_numeric_actor_ids" {
  command = plan
  variables {
    github_repository = "synthetic-owner/synthetic-repo"
    environments      = { prod = { authorized_actor_ids = ["octocat"] } }
  }
  expect_failures = [var.environments]
}
run "production_is_separate" {
  command = plan
  variables {
    github_repository = "synthetic-owner/synthetic-repo"
    environments      = { staging = {}, prod = {} }
  }
  assert {
    condition     = jsondecode(aws_iam_role.infra_apply["prod"].assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:sub"] == "repo:synthetic-owner/synthetic-repo:environment:prod" && jsondecode(aws_iam_role.deploy["prod"].assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:sub"] == "repo:synthetic-owner/synthetic-repo:environment:prod" && !can(jsondecode(aws_iam_role.deploy["prod"].assume_role_policy).Statement[0].Condition.StringLike) && jsondecode(aws_iam_role.infra_apply["prod"].assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:ref"] == "refs/heads/main"
    error_message = "Prod apply and deploy must trust only the exact prod GitHub Environment on main, as strictly as staging."
  }
  assert {
    condition     = length(aws_iam_role.infra_apply) == 2 && aws_iam_role.infra_apply["prod"].name == "bmh-prod-apply" && one([for s in jsondecode(aws_iam_policy.infrastructure["prod"].policy).Statement : s if s.Sid == "WriteEnvironmentState"]).Resource == "arn:aws:s3:::synthetic-state/bmh/prod/terraform.tfstate" && one([for s in jsondecode(aws_iam_policy.infrastructure["prod"].policy).Statement : s if s.Sid == "ConfigureEnvironmentInstance"]).Condition.StringEquals["aws:ResourceTag/Environment"] == "prod"
    error_message = "Production access must use a separate role, state path and server tag."
  }
  assert {
    condition     = contains(one([for s in jsondecode(aws_iam_role_policy.infra_plan["staging"].policy).Statement : s.Resource if s.Sid == "ReadEnvironmentParameters"]), "arn:aws:ssm:sa-east-1:000000000000:parameter/bmh/staging/allowed-cidrs") && !strcontains(aws_iam_role_policy.infra_plan["prod"].policy, "allowed-cidrs")
    error_message = "Only staging has an allow-list for its plan role to read; prod's plan role has none."
  }
  assert {
    condition     = strcontains(aws_iam_role_policy.staging_destroy["staging"].policy, "lightsail:DeleteInstance") && length(aws_iam_role_policy.staging_destroy) == 1 && !strcontains(aws_iam_policy.infrastructure["prod"].policy, "lightsail:DeleteInstance")
    error_message = "Only staging may delete its instance; prod's roles never can."
  }
}
run "reject_repository_wildcards" {
  command = plan
  variables { github_repository = "synthetic-owner/*" }
  expect_failures = [var.github_repository]
}

run "deploy_role_is_exact_environment_and_narrow" {
  command = plan
  variables {
    github_repository = "synthetic-owner/synthetic-repo"
    environments      = { staging = { dns_record = { zone_id = "ZSYNTHETIC", name = "staging.example.test" } } }
  }
  assert {
    condition = tomap(jsondecode(aws_iam_role.deploy["staging"].assume_role_policy).Statement[0].Condition.StringEquals) == tomap({
      "token.actions.githubusercontent.com:aud"                 = "sts.amazonaws.com"
      "token.actions.githubusercontent.com:repository_id"       = "456"
      "token.actions.githubusercontent.com:repository_owner_id" = "123"
      "token.actions.githubusercontent.com:sub"                 = "repo:synthetic-owner/synthetic-repo:environment:staging"
      "token.actions.githubusercontent.com:ref"                 = "refs/heads/main"
      "token.actions.githubusercontent.com:job_workflow_ref"    = "synthetic-owner/synthetic-repo/.github/workflows/deploy-environment.yml@refs/heads/main"
    }) && !can(jsondecode(aws_iam_role.deploy["staging"].assume_role_policy).Statement[0].Condition.StringLike)
    error_message = "Deploy must trust only the exact repository IDs, the exact staging GitHub Environment and the reusable deploy workflow, on main."
  }
  assert {
    condition = toset(flatten([for statement in jsondecode(aws_iam_role_policy.deploy["staging"].policy).Statement : statement.Action])) == toset([
      "lightsail:GetInstance", "lightsail:GetInstancePortStates",
      "lightsail:GetInstanceAccessDetails", "lightsail:OpenInstancePublicPorts", "lightsail:CloseInstancePublicPorts",
      "ssm:GetParameter", "ssm:GetParameters", "ssm:DescribeParameters", "kms:Decrypt",
    ])
    error_message = "Deploy policy must allow exactly server access, parameter reads and decrypt, nothing else."
  }
  assert {
    condition     = jsondecode(aws_iam_role_policy.deploy["staging"].policy).Statement[1].Condition.StringEquals["aws:ResourceTag/Environment"] == "staging" && join(",", jsondecode(aws_iam_role_policy.deploy["staging"].policy).Statement[2].Resource) == join(",", ["arn:aws:ssm:sa-east-1:000000000000:parameter/bmh/staging/*", "arn:aws:ssm:sa-east-1:000000000000:parameter/bmh/backup/staging/*"])
    error_message = "Deploy must be limited to its own environment servers and parameters."
  }
  assert {
    condition     = jsondecode(aws_iam_role.infra_plan["staging"].assume_role_policy).Statement[0].Condition.StringLike["token.actions.githubusercontent.com:sub"][1] == "repo:synthetic-owner/synthetic-repo:pull_request"
    error_message = "Plan must trust pull requests."
  }
}
