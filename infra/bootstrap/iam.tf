# Service IAM identities of each environment, owned here and applied by an admin: the user the application signs in as and,
# when backups are on, the backup writer and the restore operator. The environment pipeline holds no IAM permission, so it can
# never widen them. Each policy is static least privilege: a statement for a resource that does not exist yet is inert.
resource "aws_iam_user" "service" {
  for_each = local.service_users
  name     = "bmh-${each.value.kind}-${each.value.environment}"
  tags     = { Project = "BMH", Environment = each.value.environment }
  lifecycle { prevent_destroy = true }
}

resource "aws_iam_policy" "app" {
  for_each    = var.provisioning
  name        = local.names[each.key].app_policy
  description = "Read environment parameters and publish configured logs and backup metrics."
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    {
      Sid      = "AppParameterStore"
      Effect   = "Allow"
      Action   = ["ssm:GetParameter", "ssm:GetParameters", "ssm:GetParametersByPath"]
      Resource = "arn:aws:ssm:${var.ssm_region}:${var.aws_account_id}:parameter/bmh/${each.key}/*"
    },
    {
      Sid      = "BackupBootstrap"
      Effect   = "Allow"
      Action   = "ssm:GetParameter"
      Resource = [for name in ["aws-access-key", "aws-secret-key", "bucket", "region"] : "arn:aws:ssm:${var.ssm_region}:${var.aws_account_id}:parameter/bmh/backup/${each.key}/${name}"]
    },
    {
      # SecureString parameters are read with decryption, only through Parameter Store in this account.
      Sid       = "DecryptParameters"
      Effect    = "Allow"
      Action    = "kms:Decrypt"
      Resource  = "*"
      Condition = { StringEquals = { "kms:ViaService" = "ssm.${var.ssm_region}.amazonaws.com", "kms:CallerAccount" = var.aws_account_id } }
    },
    {
      Sid       = "PublishBackupHealth"
      Effect    = "Allow"
      Action    = "cloudwatch:PutMetricData"
      Resource  = "*"
      Condition = { StringEquals = { "cloudwatch:namespace" = "BMH/Backups", "aws:RequestedRegion" = var.aws_region } }
    },
    {
      Sid      = "PublishApplicationLogs"
      Effect   = "Allow"
      Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
      Resource = [for service in ["app", "nginx", "backup"] : "arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:/bmh/${each.key}/${service}:log-stream:*"]
    }
  ] })
  # A renamed policy is attached before the old one is detached, so the user never has less access than before.
  lifecycle { create_before_destroy = true }
}
resource "aws_iam_user_policy_attachment" "app" {
  for_each   = var.provisioning
  user       = aws_iam_user.service["${each.key}-app"].name
  policy_arn = aws_iam_policy.app[each.key].arn
  lifecycle { create_before_destroy = true }
}

resource "aws_iam_policy" "backup" {
  for_each    = local.backup_environments
  name        = local.names[each.key].backup_policy
  description = "Upload MySQL backups without read or delete access."
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Sid      = "S3BackupUpload"
    Effect   = "Allow"
    Action   = ["s3:PutObject", "s3:AbortMultipartUpload"]
    Resource = "arn:aws:s3:::${local.names[each.key].bucket}/mysql/*"
  }] })
  lifecycle { create_before_destroy = true }
}
resource "aws_iam_user_policy_attachment" "backup" {
  for_each   = local.backup_environments
  user       = aws_iam_user.service["${each.key}-backup"].name
  policy_arn = aws_iam_policy.backup[each.key].arn
  lifecycle { create_before_destroy = true }
}

resource "aws_iam_policy" "restore" {
  for_each    = local.backup_environments
  name        = local.names[each.key].restore_policy
  description = "List and download MySQL backups for operator recovery."
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    {
      Sid      = "S3RestoreDownload"
      Effect   = "Allow"
      Action   = "s3:GetObject"
      Resource = "arn:aws:s3:::${local.names[each.key].bucket}/mysql/*"
    },
    {
      Sid       = "S3ListBackups"
      Effect    = "Allow"
      Action    = "s3:ListBucket"
      Resource  = "arn:aws:s3:::${local.names[each.key].bucket}"
      Condition = { StringLike = { "s3:prefix" = ["mysql/*"] } }
    }
  ] })
  lifecycle { create_before_destroy = true }
}
resource "aws_iam_user_policy_attachment" "restore" {
  for_each   = local.backup_environments
  user       = aws_iam_user.service["${each.key}-restore"].name
  policy_arn = aws_iam_policy.restore[each.key].arn
  lifecycle { create_before_destroy = true }
}
