# Pure provider mocks: no credentials, AWS requests or infrastructure changes.
mock_provider "aws" {
  override_during = plan
  mock_data "aws_caller_identity" {
    defaults = { account_id = "000000000000" }
  }
  mock_data "aws_partition" {
    defaults = { partition = "aws" }
  }
  mock_resource "aws_lightsail_instance" {
    defaults = { public_ip_address = "203.0.113.20" }
  }
  mock_resource "aws_lightsail_static_ip_attachment" {
    defaults = { ip_address = "203.0.113.30" }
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
  blueprint_id      = "ubuntu_24_04"
  bundle_id         = "small_3_0"
  ssh_key_pair_name = "synthetic-public-key"
  ssh_cidrs         = ["203.0.113.10/32"]
  https_cidrs       = ["203.0.113.10/32"]
  metric_server     = "synthetic-staging"
}

run "staging_exposes_only_the_intended_ports" {
  command = plan
  assert {
    condition     = aws_lightsail_instance.app[0].ip_address_type == "ipv4" && toset([for rule in aws_lightsail_instance_public_ports.app[0].port_info : rule.from_port]) == toset([22, 80, 443])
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
    condition     = output.host_configuration.bmh_ssm_region == "sa-east-1" && output.host_configuration.bmh_region == "us-east-1"
    error_message = "Host setup must receive Terraform's regional settings."
  }
  variables {
    app_parameters = { domain = "staging.example.test" }
  }
  assert {
    condition     = aws_s3_bucket.backups.bucket == "bmh-staging-backups-000000000000-us-east-1" && aws_sns_topic.backups.name == "bmh-staging-backup-alerts" && aws_cloudwatch_metric_alarm.backup[0].alarm_name == "bmh-staging-backup-health"
    error_message = "Every derived resource name must follow bmh-<env>-<purpose>."
  }
  assert {
    condition     = aws_s3_bucket_public_access_block.backups.block_public_policy && aws_s3_bucket_public_access_block.backups.restrict_public_buckets && aws_s3_bucket_versioning.backups.versioning_configuration[0].status == "Enabled"
    error_message = "Backup bucket must be private and versioned."
  }
  assert {
    condition     = one([for rule in aws_s3_bucket_lifecycle_configuration.backups.rule : one(rule.expiration).days if rule.id == "mysql-backup-retention"]) == 35
    error_message = "Current backup retention must be the 35-day default."
  }
  assert {
    condition     = one([for rule in aws_s3_bucket_lifecycle_configuration.backups.rule : one(rule.noncurrent_version_expiration).noncurrent_days if rule.id == "mysql-backup-retention"]) == 7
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
  assert {
    condition     = data.aws_ssm_parameter.alert_recipient.name == "/bmh/backup/staging/alert-recipient" && aws_sns_topic_subscription.email.endpoint == "operator@example.test"
    error_message = "The alert recipient must be read from this environment's backup parameters, not passed as an input."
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
  assert {
    condition = length(aws_cloudwatch_log_group.app) == 3 && alltrue([
      for service, group in aws_cloudwatch_log_group.app : group.name == "/bmh/staging/${service}" && group.retention_in_days == 7
    ])
    error_message = "Staging must have three isolated log groups with seven-day retention."
  }
}
run "production_log_isolation" {
  command = plan
  variables { environment = "prod" }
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
    app_parameters   = { domain = "staging.example.test" }
    dns_record       = { zone_id = "ZSYNTHETIC", name = "staging.example.test" }
  }
  assert {
    condition     = length(aws_lightsail_instance.app) == 0 && length(aws_route53_record.app) == 0 && length(aws_lightsail_instance_public_ports.app) == 0 && length(aws_lightsail_static_ip_attachment.app) == 0 && length(aws_ssm_parameter.app) == 1 && length(aws_cloudwatch_log_group.app) == 3 && length(aws_cloudwatch_metric_alarm.backup) == 0
    error_message = "Inactive staging must remove compute/DNS while keeping SSM parameters and retained logs."
  }
}
run "prod_has_one_instance_and_no_static_ip_until_one_is_named" {
  command = plan
  variables { environment = "prod" }
  assert {
    condition     = length(aws_lightsail_instance.app) == 1 && length(aws_lightsail_static_ip_attachment.app) == 0 && aws_s3_bucket.backups.bucket == "bmh-prod-backups-000000000000-us-east-1" && aws_sns_topic.backups.name == "bmh-prod-backup-alerts" && aws_cloudwatch_metric_alarm.backup[0].alarm_name == "bmh-prod-backup-health"
    error_message = "Production must have one instance and its own backup alerting, and attach no static IP until one is named."
  }
}
run "naming_a_static_ip_attaches_it_and_points_dns_at_it" {
  command = plan
  variables {
    environment    = "prod"
    static_ip_name = "synthetic-prod"
    dns_record     = { zone_id = "ZSYNTHETIC", name = "prod.example.test" }
    app_parameters = { domain = "prod.example.test" }
  }
  assert {
    condition     = output.host_configuration.bmh_dns_managed && output.host_configuration.bmh_address == "203.0.113.30" && aws_route53_record.app[0].records == toset(["203.0.113.30"])
    error_message = "A managed DNS record must be reported to the host, and the static IP must be the address."
  }
  assert {
    condition     = length(aws_lightsail_static_ip_attachment.app) == 1 && aws_lightsail_static_ip_attachment.app[0].static_ip_name == "synthetic-prod" && length(aws_route53_record.app) == 1
    error_message = "A named static IP must be attached and the DNS record must follow it."
  }
}
run "staging_without_a_static_ip_publishes_the_instance_address" {
  command = plan
  variables {
    dns_record     = { zone_id = "ZSYNTHETIC", name = "staging.example.test" }
    app_parameters = { domain = "staging.example.test" }
  }
  assert {
    condition     = length(aws_lightsail_static_ip_attachment.app) == 0 && length(aws_route53_record.app) == 1
    error_message = "Without a static IP name nothing is attached and DNS uses the instance address."
  }
  assert {
    condition     = output.host_configuration.bmh_dns_managed && output.host_configuration.bmh_address == "203.0.113.20"
    error_message = "A managed DNS record must be reported to the host, and the instance IP must be the address."
  }
}
run "production_follows_the_server_switch" {
  command = plan
  variables {
    environment      = "prod"
    instance_enabled = false
  }
  assert {
    condition     = length(aws_lightsail_instance.app) == 0 && length(aws_lightsail_instance_public_ports.app) == 0
    error_message = "A switched-off environment has no server or firewall, production included, so the first production run can start without one."
  }
}
run "browser_ssh_client_can_replace_the_ssh_allow_list" {
  command = plan
  variables {
    ssh_cidrs                = []
    enable_lightsail_connect = true
  }
  assert {
    condition     = alltrue([for rule in aws_lightsail_instance_public_ports.app[0].port_info : rule.from_port != 22 || (length(rule.cidrs) == 0 && rule.cidr_list_aliases == toset(["lightsail-connect"]))])
    error_message = "With no allowed address, SSH must be reachable only through the Lightsail browser client."
  }
}
run "reject_empty_ssh_allow_list_without_the_browser_client" {
  command = plan
  variables { ssh_cidrs = [] }
  expect_failures = [var.ssh_cidrs]
}
run "server_errors_alert_exists_without_a_server_and_is_per_environment" {
  command = plan
  variables { instance_enabled = false }
  assert {
    condition     = aws_cloudwatch_log_metric_filter.server_errors.log_group_name == "/bmh/staging/nginx" && aws_cloudwatch_log_metric_filter.server_errors.metric_transformation[0].name == "ServerErrors-staging" && aws_cloudwatch_metric_alarm.server_errors.alarm_name == "bmh-staging-nginx-5xx" && aws_cloudwatch_metric_alarm.server_errors.metric_name == "ServerErrors-staging" && contains(aws_cloudwatch_metric_alarm.server_errors.alarm_actions, aws_sns_topic.backups.arn)
    error_message = "Each environment counts its own 5xx answers and alerts the backup topic, even while its server is off."
  }
}
run "by_default_the_host_is_told_the_environment_holds_real_data" {
  command = plan
  assert {
    condition     = !output.host_configuration.bmh_synthetic_data
    error_message = "By default an environment must not be reported as holding only synthetic data."
  }
}
run "the_host_is_told_when_the_environment_holds_only_synthetic_data" {
  command = plan
  variables { synthetic_data = true }
  assert {
    condition     = output.host_configuration.bmh_synthetic_data
    error_message = "synthetic_data = true must be reported to the host."
  }
}
run "without_a_dns_record_the_host_is_told_dns_is_not_managed" {
  command = plan
  assert {
    condition     = !output.host_configuration.bmh_dns_managed
    error_message = "With no dns_record the host must keep the placeholder certificate."
  }
}
run "a_switched_off_server_has_no_address" {
  command = plan
  variables { instance_enabled = false }
  assert {
    condition     = output.host_configuration.bmh_address == null
    error_message = "With no server there is no address to report."
  }
}
