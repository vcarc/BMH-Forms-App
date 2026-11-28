output "instance_name" {
  description = "Name of the Lightsail instance."
  value       = module.environment.instance_name
}
output "host_configuration" {
  description = "Nonsecret host settings that Ansible reads to configure the server."
  value       = module.environment.host_configuration
}
output "domain" {
  description = "Public DNS name of the environment, or null when none is configured."
  value       = module.environment.domain
}
