output "static_ip" {
  description = "Static IP address attached to the instance, or null when there is none."
  value       = try(module.environment[0].static_ip, null)
}
output "instance_name" {
  description = "Name of the Lightsail instance, or null when it does not exist."
  value       = try(module.environment[0].instance_name, null)
}
output "log_group_names" {
  description = "CloudWatch log group names by service."
  value       = try(module.environment[0].log_group_names, {})
}
output "host_configuration" {
  description = "Nonsecret host settings that Ansible reads to configure the server."
  value       = try(module.environment[0].host_configuration, {})
}
output "backup_user_name" {
  description = "IAM user that writes database backups, or null when backups are disabled."
  value       = try(module.environment[0].backup_user_name, null)
}
output "domain" {
  description = "Public DNS name of the environment, or null when none is configured."
  value       = try(module.environment[0].domain, null)
}
output "instance_enabled" {
  description = "Whether the server currently exists."
  value       = try(module.environment[0].instance_enabled, false)
}
output "public_ip" {
  description = "Public IPv4 address of the instance, or null when it does not exist."
  value       = try(module.environment[0].public_ip, null)
}
