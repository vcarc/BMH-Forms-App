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
  mock_resource "aws_iam_policy" {
    defaults = { arn = "arn:aws:iam::000000000000:policy/synthetic-policy" }
  }
  mock_resource "aws_sns_topic" {
    defaults = { arn = "arn:aws:sns:us-east-1:000000000000:synthetic-alerts" }
  }
}
mock_provider "aws" { alias = "ssm" }

variables {
  # All safety checks use mocked plans; protected resources are never applied.
  secret_values     = {}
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
  host_user_name    = "synthetic-host"
  backup_user_name  = "synthetic-writer"
  restore_user_name = "synthetic-restore"
  metric_server     = "synthetic-staging"
}

run "staging_without_backup_resources" {
  command = plan
  assert {
    condition     = !output.host_configuration.bmh_enable_backups && !output.host_configuration.bmh_enable_backup_monitoring && output.backup_user_name == null
    error_message = "Host setup must not enable backups or request a backup identity when Terraform disables them."
  }
  assert {
    condition     = length(aws_s3_bucket.backups) == 0 && length(aws_cloudwatch_metric_alarm.backups) == 0 && length(data.aws_iam_user.backup) == 0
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
  assert {
    condition     = jsondecode(aws_iam_policy.host.policy).Statement[0].Resource == "arn:aws:ssm:sa-east-1:000000000000:parameter/bmh/staging/*" && length(jsondecode(aws_iam_policy.host.policy).Statement) == 2 && jsondecode(aws_iam_policy.host.policy).Statement[1].Action == "kms:Decrypt" && jsondecode(aws_iam_policy.host.policy).Statement[1].Condition.StringEquals["kms:ViaService"] == "ssm.sa-east-1.amazonaws.com" && jsondecode(aws_iam_policy.host.policy).Statement[1].Condition.StringEquals["kms:CallerAccount"] == "000000000000"
    error_message = "Staging host may read only its own parameters, with no backup or production grants."
  }
}

run "backup_security_and_alert_contract" {
  command = plan
  assert {
    condition     = output.host_configuration.bmh_enable_backups && output.host_configuration.bmh_enable_backup_monitoring && output.host_configuration.bmh_enable_logging && output.host_configuration.bmh_ssm_region == "sa-east-1" && output.host_configuration.bmh_region == "us-east-1" && output.backup_user_name == "synthetic-writer"
    error_message = "Host setup must receive Terraform's backup, monitoring, logging and regional settings."
  }
  variables {
    enable_logging           = true
    enable_backups           = true
    enable_backup_monitoring = true
    alert_email              = "operator@example.test"
    app_parameters           = { domain = "staging.example.test" }
    secret_versions          = { "db-password" = 1 }
    secret_values            = { "db-password" = "synthetic-only-not-a-real-secret" }
  }
  assert {
    condition     = aws_s3_bucket.backups[0].bucket == "bmh-staging-backups-000000000000-us-east-1" && aws_iam_policy.host.name == "bmh-staging-app-policy" && aws_iam_policy.backup[0].name == "bmh-staging-backup-policy" && aws_iam_policy.restore[0].name == "bmh-staging-restore-policy" && aws_sns_topic.backups[0].name == "bmh-staging-backup-alerts" && alltrue([for alarm in aws_cloudwatch_metric_alarm.backups : startswith(alarm.alarm_name, "bmh-staging-backup-")])
    error_message = "Every derived resource name must follow bmh-<env>-<purpose>."
  }
  assert {
    condition     = toset(jsondecode(aws_iam_policy.backup[0].policy).Statement[0].Action) == toset(["s3:PutObject", "s3:AbortMultipartUpload"]) && jsondecode(aws_iam_policy.backup[0].policy).Statement[0].Resource == "${aws_s3_bucket.backups[0].arn}/mysql/*"
    error_message = "Writer must remain upload-only and restricted to mysql/*."
  }
  assert {
    condition     = jsondecode(aws_iam_policy.restore[0].policy).Statement[0].Action == "s3:GetObject" && jsondecode(aws_iam_policy.restore[0].policy).Statement[1].Condition.StringLike["s3:prefix"] == ["mysql/*"]
    error_message = "Restore must be read-only and prefix restricted."
  }
  assert {
    condition     = length(jsondecode(aws_iam_policy.host.policy).Statement[2].Resource) == 4 && alltrue([for arn in jsondecode(aws_iam_policy.host.policy).Statement[2].Resource : startswith(arn, "arn:aws:ssm:sa-east-1:000000000000:parameter/bmh/backup/staging/")])
    error_message = "Backup bootstrap requires exactly four environment-scoped parameter grants."
  }
  assert {
    condition     = aws_s3_bucket_public_access_block.backups[0].block_public_policy && aws_s3_bucket_public_access_block.backups[0].restrict_public_buckets && aws_s3_bucket_versioning.backups[0].versioning_configuration[0].status == "Enabled"
    error_message = "Backup bucket must be private and versioned."
  }
  assert {
    condition     = one([for rule in aws_s3_bucket_lifecycle_configuration.backups[0].rule : one(rule.expiration).days if rule.id == "mysql-backup-retention"]) == 7
    error_message = "Current backup retention must match the seven-day contract."
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.backups["heartbeat"].period == 3600 && aws_cloudwatch_metric_alarm.backups["heartbeat"].evaluation_periods == 2 && aws_cloudwatch_metric_alarm.backups["heartbeat"].treat_missing_data == "breaching" && aws_cloudwatch_metric_alarm.backups["health"].treat_missing_data == "notBreaching"
    error_message = "Alarm evaluation must match hourly health publication and detect missing heartbeat."
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.backups["health"].dimensions == tomap({ Environment = "staging", Server = "synthetic-staging" }) && aws_ssm_parameter.secret["db-password"].name == "/bmh/staging/db-password" && aws_ssm_parameter.secret["db-password"].type == "SecureString" && aws_ssm_parameter.secret["db-password"].value_wo_version == 1
    error_message = "Monitoring and write-only parameters must target staging, never production."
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
  assert {
    condition = toset(jsondecode(aws_iam_policy.host.policy).Statement[2].Action) == toset(["logs:CreateLogStream", "logs:PutLogEvents"]) && toset(jsondecode(aws_iam_policy.host.policy).Statement[2].Resource) == toset([
      for service in ["app", "nginx", "backup"] : "arn:aws:logs:us-east-1:000000000000:log-group:/bmh/staging/${service}:log-stream:*"
    ])
    error_message = "Host log access must be write-only and limited to its environment's streams."
  }
}
run "production_log_isolation" {
  command = plan
  variables {
    enable_logging = true
    environment    = "prod"
  }
  assert {
    condition = alltrue([for service, group in aws_cloudwatch_log_group.app : group.name == "/bmh/prod/${service}"]) && alltrue([
      for arn in jsondecode(aws_iam_policy.host.policy).Statement[2].Resource : startswith(arn, "arn:aws:logs:us-east-1:000000000000:log-group:/bmh/prod/")
    ])
    error_message = "Production logging must not grant access to staging."
  }
}

run "runtime_boundary_validation" {
  command = plan
  override_data {
    target = data.aws_iam_user.host
    values = { permissions_boundary = "arn:aws:iam::000000000000:policy/bmh-staging-app-boundary" }
  }
  variables {
    permissions_boundaries = { host = "arn:aws:iam::000000000000:policy/bmh-staging-app-boundary" }
  }
  assert {
    condition     = data.aws_iam_user.host.permissions_boundary == "arn:aws:iam::000000000000:policy/bmh-staging-app-boundary"
    error_message = "The host user must receive the operator-owned staging ceiling."
  }
}
run "reject_cross_environment_boundary" {
  command = plan
  variables {
    permissions_boundaries = { host = "arn:aws:iam::000000000000:policy/bmh-prod-app-boundary" }
  }
  expect_failures = [var.permissions_boundaries]
}

run "reject_unbounded_existing_user" {
  command = plan
  override_data {
    target = data.aws_iam_user.host
    values = { permissions_boundary = "" }
  }
  variables { permissions_boundaries = { host = "arn:aws:iam::000000000000:policy/bmh-staging-app-boundary" } }
  expect_failures = [aws_iam_policy.host]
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
    error_message = "Inactive staging must remove compute/DNS while keeping SSM, policies and retained logs."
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
