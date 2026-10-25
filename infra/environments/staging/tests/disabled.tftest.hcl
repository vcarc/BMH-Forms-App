mock_provider "aws" {
  mock_data "aws_caller_identity" { defaults = { account_id = "000000000000" } }
  mock_data "aws_partition" { defaults = { partition = "aws" } }
  mock_resource "aws_iam_policy" { defaults = { arn = "arn:aws:iam::000000000000:policy/synthetic-policy" } }
  mock_resource "aws_lightsail_instance" { defaults = { public_ip_address = "203.0.113.20" } }
}
mock_provider "aws" { alias = "ssm" }

variables {
  # Keep operator inputs in ignored tfvars files out of these mocked fixtures.
  permissions_boundaries   = {}
  dns_record               = null
  enable_logging           = false
  alert_email              = null
  secret_values            = {}
  instance_enabled         = false
  staging_expires_at       = null
  ip_address_type          = "ipv4"
  ssh_ipv6_cidrs           = []
  https_ipv6_cidrs         = []
  aws_account_id           = "000000000000"
  manage_environment       = false
  aws_region               = "us-east-1"
  ssm_region               = "sa-east-1"
  instance_name            = "bmh-staging"
  availability_zone        = "us-east-1a"
  blueprint_id             = "ubuntu_22_04"
  bundle_id                = "small_3_0"
  ssh_key_pair_name        = "YOUR_LIGHTSAIL_KEY_PAIR"
  ssh_cidrs                = ["203.0.113.10/32"]
  https_cidrs              = ["203.0.113.10/32"]
  static_ip_name           = "bmh-staging"
  host_user_name           = "bmh-app-staging"
  host_policy_name         = "BMH-Staging-ParameterStore-Policy"
  backup_user_name         = "bmh-backup-staging"
  backup_policy_name       = "BMH-Staging-S3Backup-Policy"
  restore_user_name        = "bmh-restore-staging"
  restore_policy_name      = "BMH-Staging-S3Restore-Policy"
  enable_backups           = false
  backup_bucket_name       = null
  backup_retention_days    = 7
  enable_backup_monitoring = false
  metric_server            = "bmh-staging"
  sns_topic_name           = "bmh-staging-backup-alerts"
  alarm_name_prefix        = "bmh-staging-backup"
  app_parameters = {
    domain             = "staging.example.com"
    db-user            = "bmh_user"
    mail-server        = "YOUR_TEST_SMTP_HOST"
    mail-sender        = "noreply@example.com"
    recaptcha-site-key = "YOUR_ENVIRONMENT_SITE_KEY"
  }
  secret_versions = {}

}
run "workload_resources_are_opt_in" {
  command = plan
  assert {
    condition     = length(module.environment) == 0 && output.static_ip == null
    error_message = "A disabled environment must not create resources."
  }
}

# These apply operations use provider mocks only; no AWS API is available.
run "create_disposable_staging" {
  command = apply
  variables {
    manage_environment = true
    instance_enabled   = true
    staging_expires_at = "2099-01-01T00:00:00Z"
    app_parameters     = {}
  }
  assert {
    condition     = output.instance_enabled && output.instance_name == "bmh-staging" && output.static_ip == null
    error_message = "Disposable staging must start without a reserved static IP."
  }
}
run "remove_compute_keep_foundation" {
  command = apply
  variables {
    manage_environment = true
    instance_enabled   = false
    app_parameters     = {}
  }
  assert {
    condition     = !output.instance_enabled && output.instance_name == null && output.public_ip == null && output.staging_expires_at == null && module.environment[0].host_user_name != null
    error_message = "Cleanup must remove staging compute while keeping the commissioned identity."
  }
}
run "recreate_after_cleanup" {
  command = apply
  variables {
    manage_environment = true
    instance_enabled   = true
    staging_expires_at = "2099-01-02T00:00:00Z"
    app_parameters     = {}
  }
  assert {
    condition     = output.instance_enabled && output.instance_name == "bmh-staging"
    error_message = "The same foundation must support another disposable staging session."
  }
}
