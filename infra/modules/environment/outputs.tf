output "instance_name" {
  description = "Name of the Lightsail instance, or null when it does not exist."
  value       = try(local.instance.name, null)
}
output "host_configuration" {
  description = "Nonsecret host settings that Ansible reads to configure the server."
  value = {
    bmh_environment    = var.environment
    bmh_account_id     = data.aws_caller_identity.current.account_id
    bmh_region         = var.aws_region
    bmh_ssm_region     = var.ssm_region
    bmh_server         = var.metric_server
    bmh_dns_managed    = var.dns_record != null
    bmh_synthetic_data = var.synthetic_data
    bmh_address        = local.public_address
  }
}

output "domain" {
  description = "Public DNS name of the environment, or null when none is configured."
  value       = try(aws_route53_record.app[0].fqdn, var.app_parameters["domain"], null)
}

output "instance_enabled" {
  description = "Whether the server currently exists."
  value       = var.instance_enabled
}
