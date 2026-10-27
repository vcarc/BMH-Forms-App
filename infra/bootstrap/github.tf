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
variable "github_environment_subjects" {
  description = "Roles using a GitHub Environment subject; restrict each environment to main in GitHub."
  type        = set(string)
  default     = []
  validation {
    condition     = alltrue([for name in var.github_environment_subjects : contains(var.github_environments, name)])
    error_message = "Environment subjects must belong to configured GitHub roles."
  }
}
locals {
  github_enabled      = var.github_repository != null
  github_repository   = coalesce(var.github_repository, "unused/unused")
  github_owner        = split("/", local.github_repository)[0]
  github_name         = split("/", local.github_repository)[1]
  github_subject_base = var.github_owner_id != null && var.github_repository_id != null ? "repo:${local.github_owner}@${var.github_owner_id}/${local.github_name}@${var.github_repository_id}" : "repo:${local.github_repository}"
  github_provider_arn = "arn:aws:iam::${var.aws_account_id}:oidc-provider/token.actions.githubusercontent.com"
  github_roles        = local.github_enabled ? var.github_environments : toset([])
}
# One provider per AWS account; import or reuse it if another repo already uses it.
resource "aws_iam_openid_connect_provider" "github" {
  count          = local.github_enabled && var.create_github_oidc_provider ? 1 : 0
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
  lifecycle { prevent_destroy = true }
}
resource "aws_iam_role" "github" {
  for_each             = local.github_roles
  name                 = "bmh-github-${each.key}"
  description          = "GitHub main-branch access for BMH ${each.key}."
  max_session_duration = 3600
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRoleWithWebIdentity"
      Principal = { Federated = var.create_github_oidc_provider ? aws_iam_openid_connect_provider.github[0].arn : local.github_provider_arn }
      Condition = { StringEquals = {
        "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
        "token.actions.githubusercontent.com:sub" = contains(var.github_environment_subjects, each.key) ? "${local.github_subject_base}:environment:${each.key}" : "${local.github_subject_base}:ref:refs/heads/main"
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
resource "aws_iam_role_policy" "github" {
  for_each = local.github_roles
  name     = "bmh-runner-access"
  role     = aws_iam_role.github[each.key].id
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
output "github_role_arns" {
  description = "Store each role ARN as a GitHub repository variable, not a secret."
  value       = { for name, role in aws_iam_role.github : name => role.arn }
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
  role       = aws_iam_role.github[each.key].id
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
