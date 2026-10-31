output "instance_name" {
  description = "Name of the Lightsail instance, or null when it does not exist."
  value       = try(local.instance.name, null)
}
output "host_user_name" {
  description = "IAM user that the application host runs as."
  value       = local.app_user_name
}
# Pass these values to host setup instead of maintaining separate feature flags.
output "host_configuration" {
  description = "Nonsecret host settings that Ansible reads to configure the server."
  value = {
    bmh_environment              = var.environment
    bmh_account_id               = data.aws_caller_identity.current.account_id
    bmh_region                   = var.aws_region
    bmh_ssm_region               = var.ssm_region
    bmh_server                   = var.metric_server
    bmh_enable_backups           = var.enable_backups
    bmh_enable_backup_monitoring = var.enable_backup_monitoring
    bmh_enable_logging           = var.enable_logging
  }
}
output "backup_user_name" {
  description = "IAM user that writes database backups, or null when backups are disabled."
  value       = var.enable_backups ? local.backup_user_name : null
}

output "domain" {
  description = "Public DNS name of the environment, or null when none is configured."
  value       = try(aws_route53_record.app[0].fqdn, var.app_parameters["domain"], null)
}

output "instance_enabled" {
  description = "Whether the server currently exists."
  value       = var.instance_enabled
}
output "public_ip" {
  description = "Public IPv4 address of the instance, or null when it does not exist."
  value       = try(local.instance.public_ip_address, null)
}
