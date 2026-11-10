locals {
  github_enabled      = var.github_repository != null
  github_repository   = coalesce(var.github_repository, "unused/unused")
  github_owner        = split("/", local.github_repository)[0]
  github_name         = split("/", local.github_repository)[1]
  github_subject_base = var.github_owner_id != null && var.github_repository_id != null ? "repo:${local.github_owner}@${var.github_owner_id}/${local.github_name}@${var.github_repository_id}" : "repo:${local.github_repository}"
  github_provider_arn = "arn:aws:iam::${var.aws_account_id}:oidc-provider/token.actions.githubusercontent.com"
  infrastructure_roles = local.github_enabled ? toset([
    for name in var.github_environments : name if contains(keys(var.provisioning), name)
  ]) : toset([])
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
        StringEquals = { "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com" }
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
      Condition = { StringEquals = {
        "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
        "token.actions.githubusercontent.com:sub" = "${local.github_subject_base}:environment:${each.key}"
      } }
    }]
  })
  lifecycle {
    precondition {
      condition     = (var.github_owner_id == null) == (var.github_repository_id == null)
      error_message = "Set both GitHub IDs for immutable subjects, or leave both unset."
    }
  }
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
        Action = ["logs:ListTagsForResource"]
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
        Resource = [for alarm in ["health", "heartbeat"] : "arn:aws:cloudwatch:${var.aws_region}:${var.aws_account_id}:alarm:${local.names[each.key].alarm_prefix}-${alarm}"]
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
        Resource = var.provisioning[each.key].backups ? [
          "arn:aws:s3:::${local.names[each.key].bucket}", aws_s3_bucket.state.arn
        ] : [aws_s3_bucket.state.arn]
      },
      {
        Sid      = "ReadEnvironmentDns"
        Effect   = "Allow"
        Action   = ["route53:GetHostedZone", "route53:ListResourceRecordSets", "route53:ListTagsForResource"]
        Resource = ["arn:aws:route53:::hostedzone/${try(var.provisioning[each.key].dns_record.zone_id, "Z000000000000")}"]
      },
      {
        Sid    = "ReadEnvironmentParameters"
        Effect = "Allow"
        Action = ["ssm:GetParameter", "ssm:GetParameters", "ssm:ListTagsForResource"]
        Resource = concat(
          [for name in ["db-user", "domain", "mail-server", "mail-sender", "recaptcha-site-key"] : "arn:aws:ssm:${var.ssm_region}:${var.aws_account_id}:parameter/bmh/${each.key}/${name}"],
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
      ], var.provisioning[each.key].backups ? [
      # The existence check and the settings whose action names do not start with GetBucket.
      {
        Sid      = "ReadEnvironmentBucketSettings"
        Effect   = "Allow"
        Action   = ["s3:ListBucket", "s3:GetEncryptionConfiguration", "s3:GetLifecycleConfiguration", "s3:GetAccelerateConfiguration", "s3:GetReplicationConfiguration"]
        Resource = ["arn:aws:s3:::${local.names[each.key].bucket}"]
      }
    ] : [])
  })
}
resource "aws_iam_role_policy" "runner_access" {
  for_each = local.infrastructure_roles
  name     = "bmh-runner-access"
  role     = aws_iam_role.infra_apply[each.key].id
  # Provisioning and credential setup are separately enabled below.
  # None of these grants permit changing the GitHub roles or trust.
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ReadEnvironmentState"
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = "${aws_s3_bucket.state.arn}/${local.state_keys[each.key]}"
      },
      {
        Sid       = "ListEnvironmentState"
        Effect    = "Allow"
        Action    = "s3:ListBucket"
        Resource  = aws_s3_bucket.state.arn
        Condition = { StringEquals = { "s3:prefix" = local.state_keys[each.key] } }
      },
      {
        # Same rule as the Plan role: these two reads cannot be tag-limited in Lightsail.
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
      }
    ]
  })
}
resource "aws_iam_role_policy" "credentials" {
  depends_on = [aws_iam_user.service]
  for_each   = var.enable_credential_setup ? toset(keys(var.provisioning)) : toset([])
  name       = "bmh-credential-setup"
  role       = aws_iam_role.infra_apply[each.key].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      {
        Sid    = "ReadEnvironmentParameters"
        Effect = "Allow"
        Action = ["ssm:GetParameter"]
        Resource = concat(
          [for name in ["aws-access-key", "aws-secret-key", "secret-key", "db-password", "db-root-password", "redis-password", "mail-username", "mail-password", "recaptcha-secret-key", "db-user", "domain", "mail-server", "mail-sender", "recaptcha-site-key"] : "arn:aws:ssm:${var.ssm_region}:${var.aws_account_id}:parameter/bmh/${each.key}/${name}"],
          [for name in ["aws-access-key", "aws-secret-key", "bucket", "region"] : "arn:aws:ssm:${var.ssm_region}:${var.aws_account_id}:parameter/bmh/backup/${each.key}/${name}"]
        )
      },
      {
        Sid      = "InspectEnvironmentKeys"
        Effect   = "Allow"
        Action   = ["iam:ListAccessKeys"]
        Resource = [for user in ["app", "backup"] : "arn:aws:iam::${var.aws_account_id}:user/bmh-${user}-${each.key}"]
      }
      ], [for statement in [
        {
          Sid      = "CreateStagingKeys"
          Effect   = "Allow"
          Action   = ["iam:CreateAccessKey", "iam:DeleteAccessKey"]
          Resource = [for user in ["app", "backup"] : "arn:aws:iam::${var.aws_account_id}:user/bmh-${user}-staging"]
        },
        {
          Sid    = "CreateStagingParameters"
          Effect = "Allow"
          Action = ["ssm:PutParameter"]
          Resource = concat(
            [for name in ["aws-access-key", "aws-secret-key", "secret-key", "db-password", "db-root-password", "redis-password", "mail-username", "mail-password", "recaptcha-secret-key", "db-user", "domain", "mail-server", "mail-sender", "recaptcha-site-key"] : "arn:aws:ssm:${var.ssm_region}:${var.aws_account_id}:parameter/bmh/staging/${name}"],
            [for name in ["aws-access-key", "aws-secret-key"] : "arn:aws:ssm:${var.ssm_region}:${var.aws_account_id}:parameter/bmh/backup/staging/${name}"]
          )
          Condition = { StringEquals = { "ssm:Overwrite" = "false" } }
        },
        {
          Sid      = "RecoverFailedStagingKeyWrites"
          Effect   = "Allow"
          Action   = ["ssm:DeleteParameter"]
          Resource = flatten([for prefix in ["/bmh/staging", "/bmh/backup/staging"] : [for name in ["aws-access-key", "aws-secret-key"] : "arn:aws:ssm:${var.ssm_region}:${var.aws_account_id}:parameter${prefix}/${name}"]])
        }
    ] : statement if each.key == "staging"])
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
      Condition = { StringEquals = {
        "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
        "token.actions.githubusercontent.com:sub" = "${local.github_subject_base}:environment:${each.key}"
      } }
    }]
  })
}

resource "aws_iam_role_policy" "deploy" {
  for_each = local.infrastructure_roles
  name     = "bmh-deploy-access"
  role     = aws_iam_role.deploy[each.key].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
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
      # Only staging keeps its certificate state in S3 (same grant as bmh-staging-certificates on the apply role).
      ], [for statement in [
        {
          Sid      = "SaveStagingCertificates"
          Effect   = "Allow"
          Action   = ["s3:GetObject", "s3:PutObject"]
          Resource = "${aws_s3_bucket.state.arn}/bmh/staging/certificates/${try(var.provisioning[each.key].dns_record.name, "")}.tar.gz"
        },
        {
          Sid       = "ListStagingCertificates"
          Effect    = "Allow"
          Action    = ["s3:ListBucket"]
          Resource  = aws_s3_bucket.state.arn
          Condition = { StringEquals = { "s3:prefix" = "bmh/staging/certificates/${try(var.provisioning[each.key].dns_record.name, "")}.tar.gz" } }
        }
    ] : statement if each.key == "staging" && try(var.provisioning[each.key].dns_record, null) != null])
  })
}
