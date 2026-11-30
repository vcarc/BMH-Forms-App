locals {
  github_enabled       = var.github_repository != null
  github_repository    = coalesce(var.github_repository, "unused/unused")
  github_subject_base  = "repo:${local.github_repository}"
  github_provider_arn  = "arn:aws:iam::${var.aws_account_id}:oidc-provider/token.actions.githubusercontent.com"
  infrastructure_roles = local.github_enabled ? toset(keys(var.environments)) : toset([])
  # Every GitHub role requires the STS audience and the exact numeric repository and owner IDs. A name can be released and
  # reused after a rename or deletion; the IDs cannot (https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_policies_iam-condition-keys.html).
  github_identity = {
    "token.actions.githubusercontent.com:aud"                 = "sts.amazonaws.com"
    "token.actions.githubusercontent.com:repository_id"       = var.github_repository_id
    "token.actions.githubusercontent.com:repository_owner_id" = var.github_owner_id
  }
  # The pipeline roles of an environment that lists authorized_actor_ids also require the person who started the run. This does not
  # limit what a collaborator's workflow code can do once it runs; it limits who can start a run that assumes the role.
  github_actor = { for environment, config in var.environments : environment => length(config.authorized_actor_ids) == 0 ? {} : {
    "token.actions.githubusercontent.com:actor_id" = sort(tolist(config.authorized_actor_ids))
  } }
}
# One provider per AWS account; import or reuse it if another repo already uses it.
resource "aws_iam_openid_connect_provider" "github" {
  count          = local.github_enabled && var.create_github_oidc_provider ? 1 : 0
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
  lifecycle { prevent_destroy = true }
}
resource "aws_iam_role" "infra_plan" {
  for_each             = local.infrastructure_roles
  name                 = "bmh-${each.key}-plan"
  description          = "Read-only GitHub Actions Terraform planning role for ${each.key}."
  max_session_duration = 3600
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRoleWithWebIdentity"
      Principal = { Federated = var.create_github_oidc_provider ? aws_iam_openid_connect_provider.github[0].arn : local.github_provider_arn }
      Condition = {
        StringEquals = local.github_identity
        StringLike   = { "token.actions.githubusercontent.com:sub" = ["${local.github_subject_base}:ref:refs/heads/*", "${local.github_subject_base}:pull_request"] }
      }
    }]
  })
}
resource "aws_iam_role" "infra_apply" {
  for_each             = local.infrastructure_roles
  name                 = "bmh-${each.key}-apply"
  description          = "Protected GitHub Actions Terraform apply role for ${each.key}."
  max_session_duration = 3600
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRoleWithWebIdentity"
      Principal = { Federated = var.create_github_oidc_provider ? aws_iam_openid_connect_provider.github[0].arn : local.github_provider_arn }
      # A job that names an environment carries sub = ...:environment:<name>, which is what keeps staging and prod apart. The branch is
      # not part of that subject, so ref pins the run to main (GitHub Environment branch rules do not apply to a private Free repository).
      Condition = { StringEquals = merge(local.github_identity, local.github_actor[each.key], {
        "token.actions.githubusercontent.com:sub" = "${local.github_subject_base}:environment:${each.key}"
        "token.actions.githubusercontent.com:ref" = "refs/heads/main"
      }) }
    }]
  })
}
resource "aws_iam_role_policy" "infra_plan" {
  for_each = local.infrastructure_roles
  name     = "bmh-${each.key}-plan-read-only"
  role     = aws_iam_role.infra_plan[each.key].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      {
        Sid      = "ReadEnvironmentState"
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = "${aws_s3_bucket.state.arn}/${local.state_keys[each.key]}"
      },
      {
        Sid      = "ManageEnvironmentStateLockOnly"
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = "${aws_s3_bucket.state.arn}/${local.state_keys[each.key]}.tflock"
      },
      {
        Sid       = "ListEnvironmentState"
        Effect    = "Allow"
        Action    = ["s3:ListBucket"]
        Resource  = aws_s3_bucket.state.arn
        Condition = { StringLike = { "s3:prefix" = ["${local.state_keys[each.key]}*"] } }
      },
      {
        Sid      = "LocateStateBucket"
        Effect   = "Allow"
        Action   = ["s3:GetBucketLocation"]
        Resource = aws_s3_bucket.state.arn
      },
      {
        # Lightsail checks these two reads against the wildcard resource, so an Instance ARN or
        # tag condition can never allow them. Everything that changes or connects stays tag-limited.
        Sid       = "ReadEnvironmentInstances"
        Effect    = "Allow"
        Action    = ["lightsail:GetInstance", "lightsail:GetInstancePortStates"]
        Resource  = "*"
        Condition = { StringEquals = { "aws:RequestedRegion" = var.aws_region } }
      },
      {
        Sid       = "ReadLightsailMetadata"
        Effect    = "Allow"
        Action    = ["lightsail:GetKeyPair", "lightsail:GetStaticIp", "lightsail:GetOperation", "lightsail:GetOperations"]
        Resource  = "*"
        Condition = { StringEquals = { "aws:RequestedRegion" = var.aws_region } }
      },
      {
        Sid       = "ReadLogGroupList"
        Effect    = "Allow"
        Action    = ["logs:DescribeLogGroups"]
        Resource  = "*"
        Condition = { StringEquals = { "aws:RequestedRegion" = var.aws_region } }
      },
      {
        Sid    = "ReadEnvironmentLogTags"
        Effect = "Allow"
        Action = ["logs:ListTagsForResource", "logs:DescribeMetricFilters"]
        Resource = flatten([for service in ["app", "nginx", "backup"] : [
          "arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:/bmh/${each.key}/${service}",
          "arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:/bmh/${each.key}/${service}:*"
        ]])
      },
      {
        Sid       = "ReadAlarmList"
        Effect    = "Allow"
        Action    = ["cloudwatch:DescribeAlarms"]
        Resource  = "*"
        Condition = { StringEquals = { "aws:RequestedRegion" = var.aws_region } }
      },
      {
        Sid      = "ReadEnvironmentAlarmTags"
        Effect   = "Allow"
        Action   = ["cloudwatch:ListTagsForResource"]
        Resource = ["arn:aws:cloudwatch:${var.aws_region}:${var.aws_account_id}:alarm:${local.names[each.key].alarm_prefix}-health", "arn:aws:cloudwatch:${var.aws_region}:${var.aws_account_id}:alarm:${local.names[each.key].nginx_alarm}"]
      },
      {
        Sid    = "ReadEnvironmentTopic"
        Effect = "Allow"
        Action = ["sns:GetTopicAttributes", "sns:ListTagsForResource", "sns:GetSubscriptionAttributes", "sns:ListSubscriptionsByTopic"]
        Resource = [
          "arn:aws:sns:${var.aws_region}:${var.aws_account_id}:${local.names[each.key].sns_topic}",
          "arn:aws:sns:${var.aws_region}:${var.aws_account_id}:${local.names[each.key].sns_topic}:*"
        ]
      },
      {
        Sid    = "ReadEnvironmentBuckets"
        Effect = "Allow"
        Action = ["s3:GetBucket*"]
        Resource = [
          "arn:aws:s3:::${local.names[each.key].bucket}", aws_s3_bucket.state.arn
        ]
      },
      {
        Sid      = "ReadEnvironmentDns"
        Effect   = "Allow"
        Action   = ["route53:GetHostedZone", "route53:ListResourceRecordSets", "route53:ListTagsForResource"]
        Resource = ["arn:aws:route53:::hostedzone/${try(var.environments[each.key].dns_record.zone_id, "Z000000000000")}"]
      },
      {
        Sid    = "ReadEnvironmentParameters"
        Effect = "Allow"
        Action = ["ssm:GetParameter", "ssm:GetParameters", "ssm:ListTagsForResource"]
        Resource = concat(
          [for name in concat(["db-user", "domain"], lookup(local.person_owned_parameters, each.key, [])) : "arn:aws:ssm:${var.ssm_region}:${var.aws_account_id}:parameter/bmh/${each.key}/${name}"],
          [for name in ["bucket", "region", "alert-recipient"] : "arn:aws:ssm:${var.ssm_region}:${var.aws_account_id}:parameter/bmh/backup/${each.key}/${name}"]
        )
      },
      {
        Sid       = "ReadParameterList"
        Effect    = "Allow"
        Action    = ["ssm:DescribeParameters"]
        Resource  = "*"
        Condition = { StringEquals = { "aws:RequestedRegion" = var.ssm_region } }
      }
      ], [
      # The existence check and the settings whose action names do not start with GetBucket.
      {
        Sid      = "ReadEnvironmentBucketSettings"
        Effect   = "Allow"
        Action   = ["s3:ListBucket", "s3:GetEncryptionConfiguration", "s3:GetLifecycleConfiguration", "s3:GetAccelerateConfiguration", "s3:GetReplicationConfiguration"]
        Resource = ["arn:aws:s3:::${local.names[each.key].bucket}"]
      }
    ])
  })
}
resource "aws_iam_role" "deploy" {
  for_each             = local.infrastructure_roles
  name                 = "bmh-${each.key}-deploy"
  description          = "GitHub Actions deploy role for ${each.key}: server access and parameters only."
  max_session_duration = 3600
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRoleWithWebIdentity"
      Principal = { Federated = var.create_github_oidc_provider ? aws_iam_openid_connect_provider.github[0].arn : local.github_provider_arn }
      # deploy-environment.yml is a reusable workflow, the only one that signs in with this role: job_workflow_ref names it, at main.
      Condition = { StringEquals = merge(local.github_identity, local.github_actor[each.key], {
        "token.actions.githubusercontent.com:sub"              = "${local.github_subject_base}:environment:${each.key}"
        "token.actions.githubusercontent.com:ref"              = "refs/heads/main"
        "token.actions.githubusercontent.com:job_workflow_ref" = "${local.github_repository}/.github/workflows/deploy-environment.yml@refs/heads/main"
      }) }
    }]
  })
}

resource "aws_iam_role_policy" "deploy" {
  for_each = local.infrastructure_roles
  name     = "bmh-deploy-access"
  role     = aws_iam_role.deploy[each.key].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "InspectServer"
        Effect    = "Allow"
        Action    = ["lightsail:GetInstance", "lightsail:GetInstancePortStates"]
        Resource  = "*"
        Condition = { StringEquals = { "aws:RequestedRegion" = var.aws_region } }
      },
      {
        Sid      = "ConnectToEnvironment"
        Effect   = "Allow"
        Action   = ["lightsail:GetInstanceAccessDetails", "lightsail:OpenInstancePublicPorts", "lightsail:CloseInstancePublicPorts"]
        Resource = "arn:aws:lightsail:${var.aws_region}:${var.aws_account_id}:Instance/*"
        Condition = { StringEquals = {
          "aws:ResourceTag/Project"     = "BMH"
          "aws:ResourceTag/Environment" = each.key
        } }
      },
      {
        Sid    = "ReadEnvironmentParameters"
        Effect = "Allow"
        Action = ["ssm:GetParameter", "ssm:GetParameters"]
        Resource = [
          "arn:aws:ssm:${var.ssm_region}:${var.aws_account_id}:parameter/bmh/${each.key}/*",
          "arn:aws:ssm:${var.ssm_region}:${var.aws_account_id}:parameter/bmh/backup/${each.key}/*"
        ]
      },
      {
        Sid       = "ListParameterNames"
        Effect    = "Allow"
        Action    = ["ssm:DescribeParameters"]
        Resource  = "*"
        Condition = { StringEquals = { "aws:RequestedRegion" = var.ssm_region } }
      },
      {
        Sid       = "DecryptParameters"
        Effect    = "Allow"
        Action    = "kms:Decrypt"
        Resource  = "*"
        Condition = { StringEquals = { "kms:ViaService" = "ssm.${var.ssm_region}.amazonaws.com", "kms:CallerAccount" = var.aws_account_id } }
      }
    ]
  })
}
