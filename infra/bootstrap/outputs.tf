output "state_bucket_name" {
  description = "Name of the shared private bucket that holds Terraform state."
  value       = aws_s3_bucket.state.bucket
}
output "infrastructure_role_arns" {
  description = "Use plan roles for Terraform planning and apply roles only from protected GitHub Environments."
  value = {
    plan   = { for name, role in aws_iam_role.infra_plan : name => role.arn }
    apply  = { for name, role in aws_iam_role.infra_apply : name => role.arn }
    deploy = { for name, role in aws_iam_role.deploy : name => role.arn }
  }
}
output "environment_bootstrap" {
  description = "Pass these nonsecret values to the corresponding environment root."
  value = { for environment, config in local.provisioning : environment => {
    static_ip_name = try(aws_lightsail_static_ip.environment[environment].name, null)
    static_ip      = try(aws_lightsail_static_ip.environment[environment].ip_address, null)
  } }
}
output "environments" {
  description = "Each environment's values as the bootstrap resolved them from infra/environments/<env>/terraform.tfvars.json. Applying the bootstrap makes the environment's IAM follow them."
  value       = local.provisioning
  precondition {
    condition = alltrue([for config in values(local.provisioning) :
      config.static_ip_name == null || can(regex("^[A-Za-z0-9_-]+$", config.static_ip_name))
    ])
    error_message = "Use a literal AWS static IP name without wildcards."
  }
  precondition {
    condition     = length(distinct(compact([for config in values(local.provisioning) : config.static_ip_name]))) == length(compact([for config in values(local.provisioning) : config.static_ip_name]))
    error_message = "Environments must not share a static IP."
  }
  precondition {
    condition = alltrue([for config in values(local.provisioning) : config.dns_record == null ? true : (
      can(regex("^Z[A-Z0-9]+$", config.dns_record.zone_id)) &&
      can(regex("^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$", config.dns_record.name))
    )])
    error_message = "DNS grants require an exact zone ID and a normalized DNS name."
  }
  precondition {
    condition = length(distinct([for config in values(local.provisioning) :
      "${config.dns_record.zone_id}/${config.dns_record.name}" if config.dns_record != null
    ])) == length([for config in values(local.provisioning) : config.dns_record if config.dns_record != null])
    error_message = "Each environment must own a different DNS record."
  }
}
