# Pure provider mocks: no credentials, AWS requests or infrastructure changes.
mock_provider "aws" {
  override_during = plan
  mock_data "aws_caller_identity" {
    defaults = { account_id = "000000000000" }
  }
  mock_data "aws_partition" {
    defaults = { partition = "aws" }
  }
  mock_resource "aws_s3_bucket" {
    defaults = { arn = "arn:aws:s3:::synthetic-backup-bucket" }
  }
  mock_resource "aws_sns_topic" {
    defaults = { arn = "arn:aws:sns:us-east-1:000000000000:synthetic-alerts" }
  }
}
mock_provider "aws" {
  alias = "ssm"
  mock_data "aws_ssm_parameter" { defaults = { value = "operator@example.test" } }
}

variables {
  # All safety checks use mocked plans; protected resources are never applied.
  environment       = "staging"
  aws_region        = "us-east-1"
  ssm_region        = "sa-east-1"
  instance_name     = "synthetic-staging"
  availability_zone = "us-east-1a"
  blueprint_id      = "ubuntu_22_04"
  bundle_id         = "small_3_0"
  ssh_key_pair_name = "synthetic-public-key"
  ssh_cidrs         = ["203.0.113.10/32"]
  https_cidrs       = ["203.0.113.10/32"]
  static_ip_name    = "synthetic-staging"
  metric_server     = "synthetic-staging"
}

run "staging_without_backup_resources" {
  command = plan
  assert {
    condition     = !output.host_configuration.bmh_enable_backups && !output.host_configuration.bmh_enable_backup_monitoring && output.backup_user_name == null
    error_message = "Host setup must not enable backups or request a backup identity when Terraform disables them."
  }
  assert {
    condition     = length(aws_s3_bucket.backups) == 0 && length(aws_cloudwatch_metric_alarm.backup) == 0
    error_message = "Staging must not provision backups/monitoring unless explicitly enabled."
  }
  assert {
    condition     = aws_lightsail_instance.staging[0].ip_address_type == "ipv4" && toset([for rule in aws_lightsail_instance_public_ports.app[0].port_info : rule.from_port]) == toset([22, 80, 443])
    error_message = "Only SSH, HTTP and HTTPS may be published; no database/Redis/admin ports."
  }
  assert {
    condition     = alltrue([for rule in aws_lightsail_instance_public_ports.app[0].port_info : rule.from_port != 22 || rule.cidrs == toset(["203.0.113.10/32"])])
    error_message = "SSH must retain the operator CIDR restriction."
  }
}

run "backup_security_and_alert_contract" {
  command = plan
  assert {
    condition     = output.host_configuration.bmh_enable_backups && output.host_configuration.bmh_enable_backup_monitoring && output.host_configuration.bmh_enable_logging && output.host_configuration.bmh_ssm_region == "sa-east-1" && output.host_configuration.bmh_region == "us-east-1" && output.backup_user_name == "bmh-backup-staging" && output.host_user_name == "bmh-app-staging"
    error_message = "Host setup must receive Terraform's backup, monitoring, logging and regional settings."
  }
  variables {
    enable_logging           = true
    enable_backups           = true
    enable_backup_monitoring = true
    app_parameters           = { domain = "staging.example.test" }
  }
  assert {
    condition     = aws_s3_bucket.backups[0].bucket == "bmh-staging-backups-000000000000-us-east-1" && aws_sns_topic.backups[0].name == "bmh-staging-backup-alerts" && aws_cloudwatch_metric_alarm.backup[0].alarm_name == "bmh-staging-backup-health"
    error_message = "Every derived resource name must follow bmh-<env>-<purpose>."
  }
  assert {
    condition     = aws_s3_bucket_public_access_block.backups[0].block_public_policy && aws_s3_bucket_public_access_block.backups[0].restrict_public_buckets && aws_s3_bucket_versioning.backups[0].versioning_configuration[0].status == "Enabled"
    error_message = "Backup bucket must be private and versioned."
  }
  assert {
    condition     = one([for rule in aws_s3_bucket_lifecycle_configuration.backups[0].rule : one(rule.expiration).days if rule.id == "mysql-backup-retention"]) == 35
    error_message = "Current backup retention must be the 35-day default."
  }
  assert {
    condition     = one([for rule in aws_s3_bucket_lifecycle_configuration.backups[0].rule : one(rule.noncurrent_version_expiration).noncurrent_days if rule.id == "mysql-backup-retention"]) == 7
    error_message = "A replaced or deleted backup version must stay recoverable for seven days."
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.backup[0].metric_name == "BackupHealthy" && aws_cloudwatch_metric_alarm.backup[0].namespace == "BMH/Backups" && aws_cloudwatch_metric_alarm.backup[0].statistic == "Maximum" && aws_cloudwatch_metric_alarm.backup[0].period == 3600 && aws_cloudwatch_metric_alarm.backup[0].evaluation_periods == 26 && aws_cloudwatch_metric_alarm.backup[0].datapoints_to_alarm == 26 && aws_cloudwatch_metric_alarm.backup[0].threshold == 1 && aws_cloudwatch_metric_alarm.backup[0].comparison_operator == "LessThanThreshold" && aws_cloudwatch_metric_alarm.backup[0].treat_missing_data == "breaching"
    error_message = "The one alarm must fire when no successful daily backup was reported for 26 hours."
  }
  assert {
    condition     = strcontains(aws_cloudwatch_metric_alarm.backup[0].alarm_description, "first 06:00 UTC backup")
    error_message = "The alarm description must say that a new server stays in ALARM until its first backup."
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.backup[0].dimensions == tomap({ Environment = "staging", Server = "synthetic-staging" })
    error_message = "Monitoring must target staging, never production."
  }
}

run "alert_recipient_comes_from_parameter_store" {
  command = plan
  variables {
    enable_backups           = true
    enable_backup_monitoring = true
  }
  assert {
    condition     = data.aws_ssm_parameter.alert_recipient[0].name == "/bmh/backup/staging/alert-recipient" && aws_sns_topic_subscription.email[0].endpoint == "operator@example.test"
    error_message = "The alert recipient must be read from this environment's backup parameters, not passed as an input."
  }
}
run "no_recipient_lookup_without_monitoring" {
  command = plan
  variables { enable_backups = true }
  assert {
    condition     = length(data.aws_ssm_parameter.alert_recipient) == 0 && length(aws_sns_topic_subscription.email) == 0
    error_message = "Without monitoring nothing reads the recipient."
  }
}
run "reject_world_open_ssh" {
  command = plan
  variables { ssh_cidrs = ["0.0.0.0/0"] }
  expect_failures = [var.ssh_cidrs]
}
run "reject_secret_in_plain_parameter_map" {
  command = plan
  variables { app_parameters = { "db-password" = "synthetic-only" } }
  expect_failures = [var.app_parameters]
}

run "staging_log_permissions" {
  command = plan
  variables { enable_logging = true }
  assert {
    condition = length(aws_cloudwatch_log_group.app) == 3 && alltrue([
      for service, group in aws_cloudwatch_log_group.app : group.name == "/bmh/staging/${service}" && group.retention_in_days == 7
    ])
    error_message = "Staging must have three isolated log groups with seven-day retention."
  }
}
run "production_log_isolation" {
  command = plan
  variables {
    enable_logging = true
    environment    = "prod"
  }
  assert {
    condition     = alltrue([for service, group in aws_cloudwatch_log_group.app : group.name == "/bmh/prod/${service}"])
    error_message = "Production logging must not grant access to staging."
  }
}



run "staging_dns_record" {
  command = plan
  variables {
    dns_record     = { zone_id = "ZSYNTHETIC", name = "staging.example.test" }
    app_parameters = { domain = "staging.example.test" }
  }
  assert {
    condition     = aws_route53_record.app[0].type == "A" && aws_route53_record.app[0].name == "staging.example.test" && !aws_route53_record.app[0].allow_overwrite
    error_message = "DNS must create only the chosen A record and refuse to overwrite existing records."
  }
}
run "reject_dns_domain_mismatch" {
  command = plan
  variables {
    dns_record     = { zone_id = "ZSYNTHETIC", name = "staging.example.test" }
    app_parameters = { domain = "production.example.test" }
  }
  expect_failures = [aws_route53_record.app]
}

run "inactive_staging_retains_durable_resources" {
  command = plan
  variables {
    instance_enabled = false
    enable_logging   = true
    app_parameters   = { domain = "staging.example.test" }
    dns_record       = { zone_id = "ZSYNTHETIC", name = "staging.example.test" }
  }
  assert {
    condition     = length(aws_lightsail_instance.staging) == 0 && length(aws_lightsail_instance.app) == 0 && length(aws_route53_record.app) == 0 && length(aws_lightsail_instance_public_ports.app) == 0 && length(aws_lightsail_static_ip_attachment.app) == 0 && length(aws_ssm_parameter.app) == 1 && length(aws_cloudwatch_log_group.app) == 3
    error_message = "Inactive staging must remove compute/DNS while keeping SSM parameters and retained logs."
  }
}
run "production_keeps_protected_instance_and_static_ip" {
  command = plan
  variables { environment = "prod" }
  assert {
    condition     = length(aws_lightsail_instance.app) == 1 && length(aws_lightsail_instance.staging) == 0 && length(aws_lightsail_static_ip_attachment.app) == 1
    error_message = "Production must keep its separate protected instance and static IP."
  }
}
run "reject_disabled_production" {
  command = plan
  variables {
    environment      = "prod"
    instance_enabled = false
  }
  expect_failures = [var.instance_enabled]
}
