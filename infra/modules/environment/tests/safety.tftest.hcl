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
  force_destroy     = false
}

run "force_destroy_follows_the_environment_and_nothing_else_protects_the_bucket_here" {
  command = plan
  variables { force_destroy = true }
  assert {
    condition     = aws_s3_bucket.backups.force_destroy
    error_message = "A disposable environment must be able to delete its backup bucket together with the backups inside it."
  }
}
run "the_backup_bucket_is_in_the_account_regional_namespace_so_only_this_account_can_ever_own_its_name" {
  command = plan
  assert {
    condition     = aws_s3_bucket.backups.bucket_namespace == "account-regional" && endswith(aws_s3_bucket.backups.bucket, "-000000000000-us-east-1-an")
    error_message = "The backup bucket must use the account-regional namespace, and its name must end with <account>-<region>-an as that namespace requires."
  }
}
run "the_backup_bucket_keeps_its_backups_unless_the_environment_says_otherwise" {
  command = plan
  assert {
    condition     = !aws_s3_bucket.backups.force_destroy
    error_message = "force_destroy = false must keep the bucket from being deleted while it holds backups."
  }
}

run "staging_exposes_only_the_intended_ports" {
  command = plan
  assert {
    condition     = aws_lightsail_instance.app.ip_address_type == "ipv4" && toset([for rule in aws_lightsail_instance_public_ports.app.port_info : rule.from_port]) == toset([22, 80, 443])
    error_message = "Only SSH, HTTP and HTTPS may be published; no database/Redis/admin ports."
  }
  assert {
    condition     = alltrue([for rule in aws_lightsail_instance_public_ports.app.port_info : rule.from_port != 22 || rule.cidrs == toset(["203.0.113.10/32"])])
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
    domain = "staging.example.test"
  }
  assert {
    condition     = aws_s3_bucket.backups.bucket == "bmh-staging-backups-000000000000-us-east-1-an" && aws_sns_topic.backups.name == "bmh-staging-backup-alerts" && aws_cloudwatch_metric_alarm.backup.alarm_name == "bmh-staging-backup-health"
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
    condition     = aws_cloudwatch_metric_alarm.backup.metric_name == "BackupHealthy" && aws_cloudwatch_metric_alarm.backup.namespace == "BMH/Backups" && aws_cloudwatch_metric_alarm.backup.statistic == "Maximum" && aws_cloudwatch_metric_alarm.backup.period == 3600 && aws_cloudwatch_metric_alarm.backup.evaluation_periods == 26 && aws_cloudwatch_metric_alarm.backup.datapoints_to_alarm == 26 && aws_cloudwatch_metric_alarm.backup.threshold == 1 && aws_cloudwatch_metric_alarm.backup.comparison_operator == "LessThanThreshold" && aws_cloudwatch_metric_alarm.backup.treat_missing_data == "breaching"
    error_message = "The one alarm must fire when no successful daily backup was reported for 26 hours."
  }
  assert {
    condition     = strcontains(aws_cloudwatch_metric_alarm.backup.alarm_description, "first 06:00 UTC backup")
    error_message = "The alarm description must say that a new server stays in ALARM until its first backup."
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.backup.dimensions == tomap({ Environment = "staging", Server = "synthetic-staging" })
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
    domain     = "staging.example.test"
    dns_record = { zone_id = "ZSYNTHETIC" }
  }
  assert {
    condition     = aws_route53_record.app[0].type == "A" && aws_route53_record.app[0].name == "staging.example.test" && !aws_route53_record.app[0].allow_overwrite
    error_message = "DNS must create only the chosen A record and refuse to overwrite existing records."
  }
  assert {
    condition     = aws_route53_record.app[0].ttl == 300
    error_message = "A record without its own TTL keeps the default of 300 seconds."
  }
}
run "a_dns_record_can_keep_its_own_ttl" {
  command = plan
  variables {
    domain     = "prod.example.test"
    dns_record = { zone_id = "ZSYNTHETIC", ttl = 60 }
  }
  assert {
    condition     = aws_route53_record.app[0].ttl == 60
    error_message = "The TTL an environment names must be the record's."
  }
}
run "reject_a_dns_record_without_a_domain" {
  command = plan
  variables {
    dns_record = { zone_id = "ZSYNTHETIC" }
  }
  expect_failures = [var.dns_record]
}
run "reject_a_domain_in_the_plain_parameter_map" {
  command = plan
  variables { app_parameters = { domain = "staging.example.test" } }
  expect_failures = [var.app_parameters]
}
run "the_domain_becomes_its_parameter" {
  command = plan
  variables { domain = "staging.example.test" }
  assert {
    condition     = aws_ssm_parameter.app["domain"].value == "staging.example.test" && output.domain == "staging.example.test"
    error_message = "The one domain input must become the domain parameter and the output."
  }
}

run "prod_attaches_no_static_ip_until_one_is_named" {
  command = plan
  variables { environment = "prod" }
  assert {
    condition     = length(aws_lightsail_static_ip_attachment.app) == 0 && aws_s3_bucket.backups.bucket == "bmh-prod-backups-000000000000-us-east-1-an" && aws_sns_topic.backups.name == "bmh-prod-backup-alerts" && aws_cloudwatch_metric_alarm.backup.alarm_name == "bmh-prod-backup-health"
    error_message = "Production must have one instance and its own backup alerting, and attach no static IP until one is named."
  }
}
run "naming_a_static_ip_attaches_it_and_points_dns_at_it" {
  command = plan
  variables {
    environment    = "prod"
    static_ip_name = "synthetic-prod"
    domain         = "prod.example.test"
    dns_record     = { zone_id = "ZSYNTHETIC" }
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
    domain     = "staging.example.test"
    dns_record = { zone_id = "ZSYNTHETIC" }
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
run "browser_ssh_client_can_replace_the_ssh_allow_list" {
  command = plan
  variables {
    ssh_cidrs                = []
    enable_lightsail_connect = true
  }
  assert {
    condition     = alltrue([for rule in aws_lightsail_instance_public_ports.app.port_info : rule.from_port != 22 || (length(rule.cidrs) == 0 && rule.cidr_list_aliases == toset(["lightsail-connect"]))])
    error_message = "With no allowed address, SSH must be reachable only through the Lightsail browser client."
  }
}
run "reject_empty_ssh_allow_list_without_the_browser_client" {
  command = plan
  variables { ssh_cidrs = [] }
  expect_failures = [var.ssh_cidrs]
}
run "server_errors_alert_is_per_environment" {
  command = plan
  assert {
    condition     = aws_cloudwatch_log_metric_filter.server_errors.log_group_name == "/bmh/staging/nginx" && aws_cloudwatch_log_metric_filter.server_errors.metric_transformation[0].name == "ServerErrors-staging" && aws_cloudwatch_metric_alarm.server_errors.alarm_name == "bmh-staging-nginx-5xx" && aws_cloudwatch_metric_alarm.server_errors.metric_name == "ServerErrors-staging" && contains(aws_cloudwatch_metric_alarm.server_errors.alarm_actions, aws_sns_topic.backups.arn)
    error_message = "Each environment counts its own 5xx answers and alerts the backup topic."
  }
}
run "without_a_dns_record_the_host_is_told_dns_is_not_managed" {
  command = plan
  assert {
    condition     = !output.host_configuration.bmh_dns_managed
    error_message = "Without a dns_record Terraform does not manage the environment's DNS, and must say so."
  }
}
