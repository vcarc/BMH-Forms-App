# Service IAM identities of each environment, owned here and applied by an admin: the one user the server signs in as, the app's SES SMTP
# login, and the restore operator. The environment pipeline holds no IAM permission, so it can
# never widen them. Each policy is static least privilege: a statement for a resource that does not exist yet is inert.
resource "aws_iam_user" "service" {
  for_each = local.service_users
  name     = "bmh-${each.value.kind}-${each.value.environment}"
  tags     = { Project = "BMH", Environment = each.value.environment }
  lifecycle { prevent_destroy = true }
}

resource "aws_iam_policy" "restore" {
  for_each    = var.environments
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
  for_each   = var.environments
  user       = aws_iam_user.service["${each.key}-restore"].name
  policy_arn = aws_iam_policy.restore[each.key].arn
  lifecycle { create_before_destroy = true }
}

# The identity of the server's own scripts: backup upload, backup metric and the alert email. It can read and list nothing.
# TEMPORARY: it still carries PublishApplicationLogs, because the CloudWatch agent signed in with this identity before it got its own (bmh-logs-<env>,
# below). Remove that statement once the agent runs as cwagent with the logs key on staging and logs are flowing, so no running server loses its logs.
# The description below is the original one: AWS cannot edit a policy description, so changing it would replace the policy.
resource "aws_iam_policy" "server" {
  for_each    = var.environments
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
    },
    {
      Sid      = "SendServerAlerts"
      Effect   = "Allow"
      Action   = "sns:Publish"
      Resource = "arn:aws:sns:${var.aws_region}:${var.aws_account_id}:${local.names[each.key].sns_topic}"
    }
  ] })
  lifecycle { create_before_destroy = true }
}
resource "aws_iam_user_policy_attachment" "server" {
  for_each   = var.environments
  user       = aws_iam_user.service["${each.key}-server"].name
  policy_arn = aws_iam_policy.server[each.key].arn
  lifecycle { create_before_destroy = true }
}

# The CloudWatch agent's identity, separate from the server's scripts: it only creates its log streams and writes events to this
# environment's three log groups, which Terraform creates (so no CreateLogGroup), and it can touch nothing else.
resource "aws_iam_policy" "logs" {
  for_each    = var.environments
  name        = local.names[each.key].logs_policy
  description = "Write the server's journal to this environment's CloudWatch log groups."
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Sid      = "PublishApplicationLogs"
    Effect   = "Allow"
    Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    Resource = [for service in ["app", "nginx", "backup"] : "arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:/bmh/${each.key}/${service}:log-stream:*"]
  }] })
  lifecycle { create_before_destroy = true }
}
resource "aws_iam_user_policy_attachment" "logs" {
  for_each   = var.environments
  user       = aws_iam_user.service["${each.key}-logs"].name
  policy_arn = aws_iam_policy.logs[each.key].arn
  lifecycle { create_before_destroy = true }
}

# The application's SES SMTP login. Bootstrap does not know the sending domain, so the resource is "*", limited to the SES region.
resource "aws_iam_policy" "email" {
  for_each    = var.environments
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
  for_each   = var.environments
  user       = aws_iam_user.service["${each.key}-email"].name
  policy_arn = aws_iam_policy.email[each.key].arn
  lifecycle { create_before_destroy = true }
}
