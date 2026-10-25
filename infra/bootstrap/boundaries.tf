# These ceilings are reviewed/applied by the bootstrap operator, never the pipeline.
resource "aws_iam_policy" "runtime_boundary" {
  for_each    = local.provisioning_users
  name        = "bmh-${each.value.environment}-${each.value.kind}-boundary"
  description = "Maximum runtime permissions for BMH ${each.value.environment} ${each.value.kind}."
  lifecycle { prevent_destroy = true }
  policy = jsonencode({ Version = "2012-10-17", Statement = concat(
    [for statement in [
      {
        Sid      = "ReadApplicationParameters"
        Effect   = "Allow"
        Action   = ["ssm:GetParameter", "ssm:GetParameters", "ssm:GetParametersByPath"]
        Resource = "arn:aws:ssm:${var.ssm_region}:${var.aws_account_id}:parameter/bmh/${each.value.environment}/*"
      },
      {
        Sid      = "ReadBackupSettings"
        Effect   = "Allow"
        Action   = ["ssm:GetParameter"]
        Resource = [for name in ["aws-access-key", "aws-secret-key", "bucket", "region"] : "arn:aws:ssm:${var.ssm_region}:${var.aws_account_id}:parameter/bmh/backup/${each.value.environment}/${name}"]
      },
      {
        Sid       = "DecryptViaParameterStore"
        Effect    = "Allow"
        Action    = ["kms:Decrypt"]
        Resource  = "*"
        Condition = { StringEquals = { "kms:ViaService" = "ssm.${var.ssm_region}.amazonaws.com", "kms:CallerAccount" = var.aws_account_id } }
      },
      {
        Sid       = "PublishBackupHealth"
        Effect    = "Allow"
        Action    = ["cloudwatch:PutMetricData"]
        Resource  = "*"
        Condition = { StringEquals = { "cloudwatch:namespace" = "BMH/Backups", "aws:RequestedRegion" = var.aws_region } }
      },
      {
        Sid      = "PublishEnvironmentLogs"
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = [for service in ["app", "nginx", "backup"] : "arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:/bmh/${each.value.environment}/${service}:log-stream:*"]
      }
    ] : statement if each.value.kind == "app"],
    [for statement in [{
      Sid      = "UploadBackups"
      Effect   = "Allow"
      Action   = ["s3:PutObject", "s3:AbortMultipartUpload"]
      Resource = "arn:aws:s3:::${coalesce(each.value.bucket, "unused")}/mysql/*"
    }] : statement if each.value.kind == "backup"],
    [for statement in [
      {
        Sid      = "DownloadBackups"
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = "arn:aws:s3:::${coalesce(each.value.bucket, "unused")}/mysql/*"
      },
      {
        Sid       = "ListBackups"
        Effect    = "Allow"
        Action    = ["s3:ListBucket"]
        Resource  = "arn:aws:s3:::${coalesce(each.value.bucket, "unused")}"
        Condition = { StringLike = { "s3:prefix" = ["mysql/*"] } }
      }
    ] : statement if each.value.kind == "restore"]
  ) })
}

# Users are bootstrap-owned too: existing production users must be imported here
# and bounded before environment roles may edit their dedicated managed policies.
resource "aws_iam_user" "runtime" {
  for_each             = local.provisioning_users
  name                 = "bmh-${each.value.kind}-${each.value.environment}"
  permissions_boundary = aws_iam_policy.runtime_boundary[each.key].arn
  tags                 = { Project = "BMH", Environment = each.value.environment, Purpose = "RuntimeIdentity" }
  lifecycle { prevent_destroy = true }
}
