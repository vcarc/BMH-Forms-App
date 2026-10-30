locals {
  log_group_names = { for service in ["app", "nginx", "backup"] : service => "/bmh/${var.environment}/${service}" }
}

resource "aws_cloudwatch_log_group" "app" {
  for_each          = var.enable_logging ? local.log_group_names : {}
  name              = each.value
  retention_in_days = var.log_retention_days
}

resource "aws_sns_topic" "backups" {
  count = var.enable_backup_monitoring ? 1 : 0
  name  = coalesce(var.sns_topic_name, "${local.name_prefix}-backup-alerts")
  tags  = { Project = "BMH", Environment = var.environment, ManagedBy = "Terraform" }
  lifecycle {
    precondition {
      condition     = var.enable_backups && var.alert_email != null
      error_message = "Monitoring requires backups and an alert email recipient."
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
      ArnLike      = { "aws:SourceArn" = "arn:${data.aws_partition.current.partition}:cloudwatch:${var.aws_region}:${data.aws_caller_identity.current.account_id}:alarm:${coalesce(var.alarm_name_prefix, "${local.name_prefix}-backup")}-*" }
    }
  }] })
}
resource "aws_sns_topic_subscription" "email" {
  count     = var.enable_backup_monitoring ? 1 : 0
  topic_arn = aws_sns_topic.backups[0].arn
  protocol  = "email"
  endpoint  = var.alert_email
}
resource "aws_cloudwatch_metric_alarm" "backups" {
  for_each = var.enable_backup_monitoring && var.instance_enabled ? {
    health    = { metric = "BackupHealthy", statistic = "Minimum", periods = 1, missing = "notBreaching" }
    heartbeat = { metric = "Heartbeat", statistic = "Maximum", periods = 2, missing = "breaching" }
  } : {}
  alarm_name          = "${coalesce(var.alarm_name_prefix, "${local.name_prefix}-backup")}-${each.key}"
  alarm_description   = "${var.environment} backup ${each.key}; confirm the host publishes matching dimensions."
  namespace           = "BMH/Backups"
  metric_name         = each.value.metric
  statistic           = each.value.statistic
  period              = 3600
  evaluation_periods  = each.value.periods
  datapoints_to_alarm = each.value.periods
  comparison_operator = "LessThanThreshold"
  threshold           = 1
  treat_missing_data  = each.value.missing
  dimensions          = { Environment = var.environment, Server = var.metric_server }
  alarm_actions       = [aws_sns_topic.backups[0].arn]
  ok_actions          = [aws_sns_topic.backups[0].arn]
}
