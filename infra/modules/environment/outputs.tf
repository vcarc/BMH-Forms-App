output "static_ip" { value = try(aws_lightsail_static_ip_attachment.app[0].ip_address, null) }
output "instance_name" { value = try(local.instance.name, null) }
output "app_parameter_prefix" { value = local.app_prefix }
output "host_user_name" { value = data.aws_iam_user.host.user_name }
output "backup_bucket_name" { value = var.enable_backups ? aws_s3_bucket.backups[0].bucket : null }

output "log_group_names" { value = { for service, group in aws_cloudwatch_log_group.app : service => group.name } }

# Pass these values to host setup instead of maintaining separate feature flags.
output "host_configuration" {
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
  value = var.enable_backups ? data.aws_iam_user.backup[0].user_name : null
}

output "domain" { value = try(aws_route53_record.app[0].fqdn, var.app_parameters["domain"], null) }

output "instance_enabled" { value = var.instance_enabled }
output "staging_expires_at" { value = var.environment == "staging" && var.instance_enabled ? var.staging_expires_at : null }
output "public_ip" { value = try(local.instance.public_ip_address, null) }
