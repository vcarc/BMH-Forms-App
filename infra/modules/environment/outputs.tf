output "static_ip" {
  description = "Static IP address attached to the instance, or null when there is none."
  value       = try(aws_lightsail_static_ip_attachment.app[0].ip_address, null)
}
output "instance_name" {
  description = "Name of the Lightsail instance, or null when it does not exist."
  value       = try(local.instance.name, null)
}
output "app_parameter_prefix" {
  description = "Parameter Store path prefix of this environment's application parameters."
  value       = local.app_prefix
}
output "host_user_name" {
  description = "IAM user that the application host runs as."
  value       = data.aws_iam_user.host.user_name
}
output "backup_bucket_name" {
  description = "Name of the backup bucket, or null when backups are disabled."
  value       = var.enable_backups ? aws_s3_bucket.backups[0].bucket : null
}

output "log_group_names" {
  description = "CloudWatch log group names by service."
  value       = { for service, group in aws_cloudwatch_log_group.app : service => group.name }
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
  value       = var.enable_backups ? data.aws_iam_user.backup[0].user_name : null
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
