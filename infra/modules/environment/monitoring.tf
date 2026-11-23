locals {
  alarm_prefix    = "${local.name_prefix}-backup"
  log_group_names = { for service in ["app", "nginx", "backup"] : service => "/bmh/${var.environment}/${service}" }
}

resource "aws_cloudwatch_log_group" "app" {
  for_each          = local.log_group_names
  name              = each.value
  retention_in_days = var.log_retention_days
}

# The recipient is environment configuration kept in Parameter Store with the other backup settings; it never enters git.
data "aws_ssm_parameter" "alert_recipient" {
  provider = aws.ssm
  name     = "${local.backup_prefix}/alert-recipient"
}

resource "aws_sns_topic" "backups" {
  name = "${local.name_prefix}-backup-alerts"
  tags = { Project = "BMH", Environment = var.environment, ManagedBy = "Terraform" }
}
resource "aws_sns_topic_policy" "backups" {
  arn = aws_sns_topic.backups.arn
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Sid       = "CloudWatchAlarmPublish"
    Effect    = "Allow"
    Principal = { Service = "cloudwatch.amazonaws.com" }
    Action    = "sns:Publish"
    Resource  = aws_sns_topic.backups.arn
    Condition = {
      StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id }
      ArnLike      = { "aws:SourceArn" = "arn:${data.aws_partition.current.partition}:cloudwatch:${var.aws_region}:${data.aws_caller_identity.current.account_id}:alarm:${local.name_prefix}-*" }
    }
  }] })
}
resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.backups.arn
  protocol  = "email"
  endpoint  = data.aws_ssm_parameter.alert_recipient.value
}
# One alarm: scripts/backup.sh publishes BackupHealthy=1 after each verified daily upload and nothing else, so a missing
# value is the signal. All 26 hourly periods must lack a success: 24 hours between backups plus 2 hours of slack.
# (CloudWatch allows 7 days for hourly periods.) The same alarm covers a failed backup, a stopped timer and a dead host.
resource "aws_cloudwatch_metric_alarm" "backup" {
  count               = var.instance_enabled ? 1 : 0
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
  alarm_actions       = [aws_sns_topic.backups.arn]
  ok_actions          = [aws_sns_topic.backups.arn]
}

# nginx writes its access log to the nginx log group as JSON, with the log line in body.MESSAGE. The pattern matches only a 5xx status that
# follows the request ("... HTTP/1.1" 502 162), so error-log lines and other status codes do not count. One metric per environment: the
# two environments share the account and region.
resource "aws_cloudwatch_log_metric_filter" "server_errors" {
  name           = "${local.name_prefix}-nginx-5xx"
  log_group_name = aws_cloudwatch_log_group.app["nginx"].name
  pattern        = "{ $.body.MESSAGE = %HTTP/[0-9.]+[^ ] 5[0-9][0-9] [0-9]+ % }"
  metric_transformation {
    name      = "ServerErrors-${var.environment}"
    namespace = "BMH/Nginx"
    value     = "1"
  }
}
# Not tied to instance_enabled: with no server there is no traffic, so the alarm just stays OK.
resource "aws_cloudwatch_metric_alarm" "server_errors" {
  alarm_name          = "${local.name_prefix}-nginx-5xx"
  alarm_description   = "${var.environment} answered at least 10 requests with a 5xx status in 5 minutes."
  namespace           = "BMH/Nginx"
  metric_name         = "ServerErrors-${var.environment}"
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 10
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.backups.arn]
  ok_actions          = [aws_sns_topic.backups.arn]
}
