locals {
  alarm_prefix    = "${local.name_prefix}-backup"
  log_group_names = { for service in ["app", "nginx", "backup"] : service => "/bmh/${var.environment}/${service}" }
}

resource "aws_cloudwatch_log_group" "app" {
  for_each          = var.enable_logging ? local.log_group_names : {}
  name              = each.value
  retention_in_days = var.log_retention_days
}

# The recipient is environment configuration kept in Parameter Store with the other backup settings; it never enters git.
data "aws_ssm_parameter" "alert_recipient" {
  provider = aws.ssm
  count    = var.enable_backup_monitoring ? 1 : 0
  name     = "${local.backup_prefix}/alert-recipient"
}

resource "aws_sns_topic" "backups" {
  count = var.enable_backup_monitoring ? 1 : 0
  name  = "${local.name_prefix}-backup-alerts"
  tags  = { Project = "BMH", Environment = var.environment, ManagedBy = "Terraform" }
  lifecycle {
    precondition {
      condition     = var.enable_backups
      error_message = "Monitoring requires backups."
    }
  }
}
resource "aws_sns_topic_policy" "backups" {
  count = var.enable_backup_monitoring ? 1 : 0
  arn   = aws_sns_topic.backups[0].arn
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Sid       = "CloudWatchAlarmPublish"
    Effect    = "Allow"
    Principal = { Service = "cloudwatch.amazonaws.com" }
    Action    = "sns:Publish"
    Resource  = aws_sns_topic.backups[0].arn
    Condition = {
      StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id }
      ArnLike      = { "aws:SourceArn" = "arn:${data.aws_partition.current.partition}:cloudwatch:${var.aws_region}:${data.aws_caller_identity.current.account_id}:alarm:${local.alarm_prefix}-*" }
    }
  }] })
}
resource "aws_sns_topic_subscription" "email" {
  count     = var.enable_backup_monitoring ? 1 : 0
  topic_arn = aws_sns_topic.backups[0].arn
  protocol  = "email"
  endpoint  = data.aws_ssm_parameter.alert_recipient[0].value
}
# One alarm: scripts/backup.sh publishes BackupHealthy=1 after each verified daily upload and nothing else, so a missing
# value is the signal. All 26 hourly periods must lack a success: 24 hours between backups plus 2 hours of slack.
# (CloudWatch allows 7 days for hourly periods.) The same alarm covers a failed backup, a stopped timer and a dead host.
resource "aws_cloudwatch_metric_alarm" "backup" {
  count               = var.enable_backup_monitoring && var.instance_enabled ? 1 : 0
  alarm_name          = "${local.alarm_prefix}-health"
  alarm_description   = "${var.environment} has had no successful daily backup for 26 hours. Expected to stay in ALARM on a new server until the first 06:00 UTC backup, or start bmh-backup@<user>.service by hand once."
  namespace           = "BMH/Backups"
  metric_name         = "BackupHealthy"
  statistic           = "Maximum"
  period              = 3600
  evaluation_periods  = 26
  datapoints_to_alarm = 26
  comparison_operator = "LessThanThreshold"
  threshold           = 1
  treat_missing_data  = "breaching"
  dimensions          = { Environment = var.environment, Server = var.metric_server }
  alarm_actions       = [aws_sns_topic.backups[0].arn]
  ok_actions          = [aws_sns_topic.backups[0].arn]
}

# The former health alarm keeps its identity; the heartbeat alarm is no longer declared.
moved {
  from = aws_cloudwatch_metric_alarm.backups["health"]
  to   = aws_cloudwatch_metric_alarm.backup[0]
}
