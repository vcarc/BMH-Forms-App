output "static_ip" { value = try(module.environment[0].static_ip, null) }
output "instance_name" { value = try(module.environment[0].instance_name, null) }
output "log_group_names" { value = try(module.environment[0].log_group_names, {}) }
output "host_configuration" { value = try(module.environment[0].host_configuration, {}) }
output "backup_user_name" { value = try(module.environment[0].backup_user_name, null) }
output "domain" { value = try(module.environment[0].domain, null) }
output "instance_enabled" { value = try(module.environment[0].instance_enabled, false) }
output "public_ip" { value = try(module.environment[0].public_ip, null) }
