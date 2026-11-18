output "instance_name" {
  description = "Name of the Lightsail instance, or null when it does not exist."
  value       = try(module.environment[0].instance_name, null)
}
output "host_configuration" {
  description = "Nonsecret host settings that Ansible reads to configure the server."
  value       = try(module.environment[0].host_configuration, {})
}
output "domain" {
  description = "Public DNS name of the environment, or null when none is configured."
  value       = try(module.environment[0].domain, null)
}
output "instance_enabled" {
  description = "Whether the server currently exists."
  value       = try(module.environment[0].instance_enabled, false)
}
