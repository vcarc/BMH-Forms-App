# Service IAM identities of each environment, owned here and applied by an admin: the one user the server signs in as, the app's SES SMTP
# login, the restore operator, and the app and backup users the server is moving away from. The environment pipeline holds no IAM permission, so it can
# never widen them. Each policy is static least privilege: a statement for a resource that does not exist yet is inert.
resource "aws_iam_user" "service" {
  for_each = local.service_users
  name     = "bmh-${each.value.kind}-${each.value.environment}"
  tags     = { Project = "BMH", Environment = each.value.environment }
  lifecycle { prevent_destroy = true }
}

resource "aws_iam_policy" "app" {
  for_each = var.provisioning
  name     = local.names[each.key].app_policy
  # AWS cannot edit a policy description: changing it replaces the policy, so this text stays as created.
  description = "Read environment parameters and publish configured logs and backup metrics."
  policy = jsonencode({ Version = "2012-10-17", Statement = [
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
  for_each    = var.provisioning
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
  for_each   = var.provisioning
  user       = aws_iam_user.service["${each.key}-backup"].name
  policy_arn = aws_iam_policy.backup[each.key].arn
  lifecycle { create_before_destroy = true }
}

resource "aws_iam_policy" "restore" {
  for_each    = var.provisioning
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
  for_each   = var.provisioning
  user       = aws_iam_user.service["${each.key}-restore"].name
  policy_arn = aws_iam_policy.restore[each.key].arn
  lifecycle { create_before_destroy = true }
}

# The one identity of the server: backup upload, backup metric and logs. It can read and list nothing.
resource "aws_iam_policy" "server" {
  for_each    = var.provisioning
  name        = local.names[each.key].server_policy
  description = "Upload MySQL backups and publish configured logs and backup metrics from the server."
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    {
      Sid      = "S3BackupUpload"
      Effect   = "Allow"
      Action   = ["s3:PutObject", "s3:AbortMultipartUpload"]
      Resource = "arn:aws:s3:::${local.names[each.key].bucket}/mysql/*"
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
  lifecycle { create_before_destroy = true }
}
resource "aws_iam_user_policy_attachment" "server" {
  for_each   = var.provisioning
  user       = aws_iam_user.service["${each.key}-server"].name
  policy_arn = aws_iam_policy.server[each.key].arn
  lifecycle { create_before_destroy = true }
}

# The application's SES SMTP login. Bootstrap does not know the sending domain, so the resource is "*", limited to the SES region.
resource "aws_iam_policy" "email" {
  for_each    = var.provisioning
  name        = local.names[each.key].email_policy
  description = "Send the application's email through SES SMTP."
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Sid       = "SendApplicationEmail"
    Effect    = "Allow"
    Action    = "ses:SendRawEmail"
    Resource  = "*"
    Condition = { StringEquals = { "aws:RequestedRegion" = var.ssm_region } }
  }] })
  lifecycle { create_before_destroy = true }
}
resource "aws_iam_user_policy_attachment" "email" {
  for_each   = var.provisioning
  user       = aws_iam_user.service["${each.key}-email"].name
  policy_arn = aws_iam_policy.email[each.key].arn
  lifecycle { create_before_destroy = true }
}
