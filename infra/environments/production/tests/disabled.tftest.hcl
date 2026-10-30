mock_provider "aws" {}
mock_provider "aws" { alias = "ssm" }

variables {
  aws_account_id           = "000000000000"
  manage_environment       = false
  aws_region               = "us-east-1"
  ssm_region               = "sa-east-1"
  instance_name            = "bmh-prod"
  availability_zone        = "us-east-1a"
  blueprint_id             = "ubuntu_22_04"
  bundle_id                = "small_3_0"
  ssh_key_pair_name        = "YOUR_LIGHTSAIL_KEY_PAIR"
  ssh_cidrs                = ["203.0.113.10/32"]
  https_cidrs              = ["0.0.0.0/0"]
  static_ip_name           = "bmh-prod"
  host_user_name           = "bmh-app-prod"
  host_policy_name         = "bmh-production-host-policy"
  backup_user_name         = "bmh-backup-prod"
  backup_policy_name       = "bmh-production-backup-policy"
  restore_user_name        = "bmh-restore-prod"
  restore_policy_name      = "bmh-production-restore-policy"
  enable_backups           = false
  backup_bucket_name       = null
  backup_retention_days    = 7
  enable_backup_monitoring = false
  metric_server            = "bmh-forms-app"
  sns_topic_name           = "bmh-backup-alerts"
  alarm_name_prefix        = "bmh-backup"
  app_parameters = {
    domain             = "app.example.com"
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
