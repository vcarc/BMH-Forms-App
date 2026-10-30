variable "github_repository" {
  description = "Repository allowed to assume the GitHub roles (owner/repository)."
  type        = string
  default     = null
  validation {
    condition     = var.github_repository == null || can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repository))
    error_message = "Use owner/repository, without a URL or wildcard."
  }
}
variable "github_owner_id" {
  description = "Set with github_repository_id when GitHub uses immutable OIDC subjects."
  type        = string
  default     = null
  validation {
    condition     = var.github_owner_id == null || can(regex("^[0-9]+$", var.github_owner_id))
    error_message = "GitHub owner ID must contain digits only."
  }
}
variable "github_repository_id" {
  type    = string
  default = null
  validation {
    condition     = var.github_repository_id == null || can(regex("^[0-9]+$", var.github_repository_id))
    error_message = "GitHub repository ID must contain digits only."
  }
}
variable "github_environments" {
  description = "Create production access only when production adoption is ready."
  type        = set(string)
  default     = ["staging"]
  validation {
    condition     = alltrue([for name in var.github_environments : contains(["staging", "prod"], name)])
    error_message = "GitHub roles support staging and prod."
  }
}
variable "create_github_oidc_provider" {
  description = "False reuses the account's existing GitHub OIDC provider."
  type        = bool
  default     = false
}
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
  name                 = "gha-${each.key == "prod" ? "production" : each.key}-plan"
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
        StringLike   = { "token.actions.githubusercontent.com:sub" = "${local.github_subject_base}:ref:refs/heads/*" }
      }
    }]
  })
}
resource "aws_iam_role" "infra_apply" {
  for_each             = local.infrastructure_roles
  name                 = "gha-${each.key == "prod" ? "production" : each.key}-apply"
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
        "token.actions.githubusercontent.com:sub" = "${local.github_subject_base}:environment:${each.key == "prod" ? "production" : each.key}"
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
  name     = "gha-${each.key == "prod" ? "production" : each.key}-plan-read-only"
  role     = aws_iam_role.infra_plan[each.key].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ReadEnvironmentState"
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = "${aws_s3_bucket.state.arn}/bmh/${each.key == "prod" ? "production" : "staging"}/terraform.tfstate"
      },
      {
        Sid      = "ManageEnvironmentStateLockOnly"
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = "${aws_s3_bucket.state.arn}/bmh/${each.key == "prod" ? "production" : "staging"}/terraform.tfstate.tflock"
      },
      {
        Sid       = "ListEnvironmentState"
        Effect    = "Allow"
        Action    = ["s3:ListBucket"]
        Resource  = aws_s3_bucket.state.arn
        Condition = { StringLike = { "s3:prefix" = ["bmh/${each.key == "prod" ? "production" : "staging"}/terraform.tfstate*"] } }
      },
      {
        Sid      = "LocateStateBucket"
        Effect   = "Allow"
        Action   = ["s3:GetBucketLocation"]
        Resource = aws_s3_bucket.state.arn
      },
      {
        Sid      = "ReadEnvironmentInstances"
        Effect   = "Allow"
        Action   = ["lightsail:GetInstance", "lightsail:GetInstancePortStates"]
        Resource = "arn:aws:lightsail:${var.aws_region}:${var.aws_account_id}:Instance/*"
        Condition = { StringEquals = {
          "aws:RequestedRegion"         = var.aws_region
          "aws:ResourceTag/Project"     = "BMH"
          "aws:ResourceTag/Environment" = each.key
        } }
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
        Resource = [for alarm in ["health", "heartbeat"] : "arn:aws:cloudwatch:${var.aws_region}:${var.aws_account_id}:alarm:${var.provisioning[each.key].alarm_name_prefix}-${alarm}"]
      },
      {
        Sid    = "ReadEnvironmentTopic"
        Effect = "Allow"
        Action = ["sns:GetTopicAttributes", "sns:ListTagsForResource", "sns:GetSubscriptionAttributes", "sns:ListSubscriptionsByTopic"]
        Resource = [
          "arn:aws:sns:${var.aws_region}:${var.aws_account_id}:${var.provisioning[each.key].sns_topic_name}",
          "arn:aws:sns:${var.aws_region}:${var.aws_account_id}:${var.provisioning[each.key].sns_topic_name}:*"
        ]
      },
      {
        Sid    = "ReadEnvironmentIdentities"
        Effect = "Allow"
        Action = ["iam:GetUser", "iam:ListUserTags", "iam:ListAttachedUserPolicies", "iam:GetPolicy", "iam:GetPolicyVersion", "iam:ListPolicyVersions", "iam:ListPolicyTags"]
        Resource = concat(
          [for user in values(local.provisioning_users) : user.user_arn if user.environment == each.key],
          [for user in values(local.provisioning_users) : "arn:aws:iam::${var.aws_account_id}:policy/${user.policy}" if user.environment == each.key]
        )
      },
      {
        Sid    = "ReadEnvironmentBuckets"
        Effect = "Allow"
        Action = ["s3:GetBucket*"]
        Resource = try(var.provisioning[each.key].backup_bucket_name, null) == null ? [aws_s3_bucket.state.arn] : [
          "arn:aws:s3:::${var.provisioning[each.key].backup_bucket_name}", aws_s3_bucket.state.arn
        ]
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
          [for name in ["db-user", "domain", "mail-server", "mail-sender", "recaptcha-site-key"] : "arn:aws:ssm:${var.ssm_region}:${var.aws_account_id}:parameter/bmh/${each.key == "prod" ? "prod" : "staging"}/${name}"],
          [for name in ["bucket", "region"] : "arn:aws:ssm:${var.ssm_region}:${var.aws_account_id}:parameter/bmh/backup/${each.key}/${name}"]
        )
      },
      {
        Sid       = "ReadParameterList"
        Effect    = "Allow"
        Action    = ["ssm:DescribeParameters"]
        Resource  = "*"
        Condition = { StringEquals = { "aws:RequestedRegion" = var.ssm_region } }
      }
    ]
  })
}
resource "aws_iam_role_policy" "github" {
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
        Resource = "${aws_s3_bucket.state.arn}/bmh/${each.key == "prod" ? "production" : "staging"}/terraform.tfstate"
      },
      {
        Sid       = "ListEnvironmentState"
        Effect    = "Allow"
        Action    = "s3:ListBucket"
        Resource  = aws_s3_bucket.state.arn
        Condition = { StringEquals = { "s3:prefix" = "bmh/${each.key == "prod" ? "production" : "staging"}/terraform.tfstate" } }
      },
      {
        Sid      = "InspectServer"
        Effect   = "Allow"
        Action   = ["lightsail:GetInstance", "lightsail:GetInstancePortStates"]
        Resource = "arn:aws:lightsail:${var.aws_region}:${var.aws_account_id}:Instance/*"
        Condition = { StringEquals = {
          "aws:RequestedRegion"         = var.aws_region
          "aws:ResourceTag/Project"     = "BMH"
          "aws:ResourceTag/Environment" = each.key
        } }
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
output "infrastructure_role_arns" {
  description = "Use plan roles for Terraform planning and apply roles only from protected GitHub Environments."
  value = {
    plan  = { for name, role in aws_iam_role.infra_plan : name => role.arn }
    apply = { for name, role in aws_iam_role.infra_apply : name => role.arn }
  }
}

variable "enable_credential_setup" {
  description = "Allow environment credential commissioning after reviewing the host IAM policies."
  type        = bool
  default     = false
  validation {
    condition     = !var.enable_credential_setup || length(var.provisioning) > 0
    error_message = "Credential setup requires bootstrap-owned bounded users in the provisioning map."
  }
}

resource "aws_iam_role_policy" "credentials" {
  depends_on = [aws_iam_user.runtime]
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

variable "ssm_region" {
  type    = string
  default = "sa-east-1"
}
