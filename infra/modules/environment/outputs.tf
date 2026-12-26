output "instance_name" {
  description = "Name of the Lightsail instance."
  value       = aws_lightsail_instance.app.name
}
output "host_configuration" {
  description = "Nonsecret host settings that Ansible reads to configure the server."
  value = {
    bmh_environment = var.environment
    bmh_region      = var.aws_region
    bmh_ssm_region  = var.ssm_region
    bmh_server      = var.metric_server
    # CD links the environment by its domain only when this is true. The playbooks of earlier releases refuse to run without it, so a rollback needs it.
    bmh_dns_managed = var.dns_record != null
    bmh_address     = local.public_address
  }
}

output "domain" {
  description = "Public DNS name of the environment, or null when none is configured."
  value       = try(aws_route53_record.app[0].fqdn, var.domain, null)
}
