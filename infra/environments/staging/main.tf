terraform {
  required_version = ">= 1.11.0, < 2.0.0"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
  backend "s3" {}
}
provider "aws" {
  region              = var.aws_region
  allowed_account_ids = [var.aws_account_id]
  default_tags { tags = { Project = "BMH", Environment = "staging", ManagedBy = "Terraform" } }
}
provider "aws" {
  alias               = "ssm"
  region              = var.ssm_region
  allowed_account_ids = [var.aws_account_id]
  default_tags { tags = { Project = "BMH", Environment = "staging", ManagedBy = "Terraform" } }
}
module "environment" {
  source                   = "../../modules/environment"
  count                    = var.manage_environment ? 1 : 0
  providers                = { aws = aws, aws.ssm = aws.ssm }
  environment              = "staging"
  instance_enabled         = var.instance_enabled
  staging_expires_at       = var.staging_expires_at
  aws_region               = var.aws_region
  ssm_region               = var.ssm_region
  instance_name            = var.instance_name
  availability_zone        = var.availability_zone
  blueprint_id             = var.blueprint_id
  bundle_id                = var.bundle_id
  ssh_key_pair_name        = var.ssh_key_pair_name
  ip_address_type          = var.ip_address_type
  ssh_ipv6_cidrs           = var.ssh_ipv6_cidrs
  https_ipv6_cidrs         = var.https_ipv6_cidrs
  ssh_cidrs                = var.ssh_cidrs
  https_cidrs              = var.https_cidrs
  static_ip_name           = var.static_ip_name
  permissions_boundaries   = var.permissions_boundaries
  host_user_name           = var.host_user_name
  host_policy_name         = var.host_policy_name
  backup_user_name         = var.backup_user_name
  backup_policy_name       = var.backup_policy_name
  restore_user_name        = var.restore_user_name
  restore_policy_name      = var.restore_policy_name
  enable_backups           = var.enable_backups
  backup_bucket_name       = var.backup_bucket_name
  backup_retention_days    = var.backup_retention_days
  enable_logging           = var.enable_logging
  enable_backup_monitoring = var.enable_backup_monitoring
  metric_server            = var.metric_server
  sns_topic_name           = var.sns_topic_name
  alarm_name_prefix        = var.alarm_name_prefix
  alert_email              = var.alert_email
  dns_record               = var.dns_record
  app_parameters           = var.app_parameters
  secret_versions          = var.secret_versions
  secret_values            = var.secret_values
}
output "static_ip" { value = try(module.environment[0].static_ip, null) }
output "instance_name" { value = try(module.environment[0].instance_name, null) }

output "log_group_names" { value = try(module.environment[0].log_group_names, {}) }

output "host_configuration" { value = try(module.environment[0].host_configuration, {}) }
output "backup_user_name" { value = try(module.environment[0].backup_user_name, null) }

output "domain" { value = try(module.environment[0].domain, null) }

# Adoption of a staging server from the original protected resource layout.
moved {
  from = module.environment[0].aws_lightsail_instance.app[0]
  to   = module.environment[0].aws_lightsail_instance.staging[0]
}
output "instance_enabled" { value = try(module.environment[0].instance_enabled, false) }
output "staging_expires_at" { value = try(module.environment[0].staging_expires_at, null) }
output "public_ip" { value = try(module.environment[0].public_ip, null) }
