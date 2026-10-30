data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}
locals {
  name_prefix         = "bmh-${var.environment}"
  app_prefix          = "/bmh/${var.environment}"
  backup_prefix       = "/bmh/backup/${var.environment}"
  ssm_arn             = "arn:${data.aws_partition.current.partition}:ssm:${var.ssm_region}:${data.aws_caller_identity.current.account_id}:parameter"
  backup_bucket_name  = "${local.name_prefix}-backups-${data.aws_caller_identity.current.account_id}-${var.aws_region}"
  backup_secret_names = ["aws-access-key", "aws-secret-key", "bucket", "region"]
  host_statements = concat([
    {
      Sid      = "AppParameterStore"
      Effect   = "Allow"
      Action   = ["ssm:GetParameter", "ssm:GetParameters", "ssm:GetParametersByPath"]
      Resource = "${local.ssm_arn}${local.app_prefix}/*"
    },
    {
      # SecureString parameters are read with decryption. Same ceiling as the bootstrap boundary: only through Parameter Store.
      Sid      = "DecryptParameters"
      Effect   = "Allow"
      Action   = "kms:Decrypt"
      Resource = "*"
      Condition = { StringEquals = {
        "kms:ViaService"    = "ssm.${var.ssm_region}.amazonaws.com"
        "kms:CallerAccount" = data.aws_caller_identity.current.account_id
      } }
    }
    ], var.enable_backups ? [{
      Sid      = "BackupBootstrap"
      Effect   = "Allow"
      Action   = "ssm:GetParameter"
      Resource = [for name in local.backup_secret_names : "${local.ssm_arn}${local.backup_prefix}/${name}"]
      }] : [], var.enable_backup_monitoring ? [{
      Sid      = "PublishBackupHealth"
      Effect   = "Allow"
      Action   = "cloudwatch:PutMetricData"
      Resource = "*"
      Condition = { StringEquals = {
        "cloudwatch:namespace" = "BMH/Backups"
        "aws:RequestedRegion"  = var.aws_region
      } }
      }] : [], var.enable_logging ? [{
      Sid      = "PublishApplicationLogs"
      Effect   = "Allow"
      Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
      Resource = [for name in values(local.log_group_names) : "arn:${data.aws_partition.current.partition}:logs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:log-group:${name}:log-stream:*"]
  }] : [])
}
# Bootstrap owns users and their boundaries; access keys stay outside state.
data "aws_iam_user" "host" {
  user_name = var.host_user_name
}
resource "aws_iam_policy" "host" {
  lifecycle {
    create_before_destroy = true
    precondition {
      condition     = !contains(keys(var.permissions_boundaries), "host") || data.aws_iam_user.host.permissions_boundary == lookup(var.permissions_boundaries, "host", null)
      error_message = "Import and bound the host user in bootstrap before managing its policy."
    }
  }
  depends_on  = [data.aws_iam_user.host]
  name        = "${local.name_prefix}-app-policy"
  description = "Read environment parameters and publish configured logs and backup metrics."
  policy      = jsonencode({ Version = "2012-10-17", Statement = local.host_statements })
}
resource "aws_iam_user_policy_attachment" "host" {
  user       = data.aws_iam_user.host.user_name
  policy_arn = aws_iam_policy.host.arn
  # A renamed policy is attached before the old one is detached, so the user never has less access than before.
  lifecycle { create_before_destroy = true }
}
data "aws_iam_user" "backup" {
  count     = var.enable_backups ? 1 : 0
  user_name = var.backup_user_name
}
resource "aws_iam_policy" "backup" {
  lifecycle {
    create_before_destroy = true
    precondition {
      condition     = !contains(keys(var.permissions_boundaries), "backup") || data.aws_iam_user.backup[0].permissions_boundary == lookup(var.permissions_boundaries, "backup", null)
      error_message = "Import and bound the backup user in bootstrap before managing its policy."
    }
  }
  depends_on  = [data.aws_iam_user.backup]
  count       = var.enable_backups ? 1 : 0
  name        = "${local.name_prefix}-backup-policy"
  description = "Upload MySQL backups without read or delete access."
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Sid      = "S3BackupUpload"
    Effect   = "Allow"
    Action   = ["s3:PutObject", "s3:AbortMultipartUpload"]
    Resource = "${aws_s3_bucket.backups[0].arn}/mysql/*"
  }] })
}
resource "aws_iam_user_policy_attachment" "backup" {
  count      = var.enable_backups ? 1 : 0
  user       = data.aws_iam_user.backup[0].user_name
  policy_arn = aws_iam_policy.backup[0].arn
  lifecycle { create_before_destroy = true }
}
data "aws_iam_user" "restore" {
  count     = var.enable_backups ? 1 : 0
  user_name = var.restore_user_name
}
resource "aws_iam_policy" "restore" {
  lifecycle {
    create_before_destroy = true
    precondition {
      condition     = !contains(keys(var.permissions_boundaries), "restore") || data.aws_iam_user.restore[0].permissions_boundary == lookup(var.permissions_boundaries, "restore", null)
      error_message = "Import and bound the restore user in bootstrap before managing its policy."
    }
  }
  depends_on  = [data.aws_iam_user.restore]
  count       = var.enable_backups ? 1 : 0
  name        = "${local.name_prefix}-restore-policy"
  description = "List and download MySQL backups for operator recovery."
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    {
      Sid      = "S3RestoreDownload"
      Effect   = "Allow"
      Action   = "s3:GetObject"
      Resource = "${aws_s3_bucket.backups[0].arn}/mysql/*"
    },
    {
      Sid       = "S3ListBackups"
      Effect    = "Allow"
      Action    = "s3:ListBucket"
      Resource  = aws_s3_bucket.backups[0].arn
      Condition = { StringLike = { "s3:prefix" = ["mysql/*"] } }
    }
  ] })
}
resource "aws_iam_user_policy_attachment" "restore" {
  count      = var.enable_backups ? 1 : 0
  user       = data.aws_iam_user.restore[0].user_name
  policy_arn = aws_iam_policy.restore[0].arn
  lifecycle { create_before_destroy = true }
}
