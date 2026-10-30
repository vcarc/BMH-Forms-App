variable "aws_account_id" {
  description = "12-digit AWS account ID. The providers refuse to run in any other account."
  type        = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "Enter a 12-digit AWS account ID."
  }
}
variable "state_bucket_name" {
  description = "Name of the shared Terraform state bucket. Defaults to bmh-terraform-state-<account>-<region>."
  type        = string
  default     = null
  validation {
    condition     = var.state_bucket_name == null || can(regex("^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$", var.state_bucket_name))
    error_message = "The state bucket name must be a valid S3 bucket name."
  }
}
variable "aws_region" {
  description = "AWS region for the workload: Lightsail, logs, alarms and backups."
  type        = string
  default     = "us-east-1"
}
variable "github_repository" {
  description = "Repository allowed to assume the GitHub roles (owner/repository)."
  type        = string
  default     = null
  validation {
    condition     = var.github_repository == null || can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repository))
    error_message = "Use owner/repository, without a URL or wildcard."
  }
}
variable "github_owner_id" {
  description = "Set with github_repository_id when GitHub uses immutable OIDC subjects."
  type        = string
  default     = null
  validation {
    condition     = var.github_owner_id == null || can(regex("^[0-9]+$", var.github_owner_id))
    error_message = "GitHub owner ID must contain digits only."
  }
}
variable "github_repository_id" {
  description = "Numeric GitHub repository ID. Set it together with the owner ID for immutable OIDC subjects, or leave both unset."
  type        = string
  default     = null
  validation {
    condition     = var.github_repository_id == null || can(regex("^[0-9]+$", var.github_repository_id))
    error_message = "GitHub repository ID must contain digits only."
  }
}
variable "github_environments" {
  description = "Create production access only when production adoption is ready."
  type        = set(string)
  default     = ["staging"]
  validation {
    condition     = alltrue([for name in var.github_environments : contains(["staging", "prod"], name)])
    error_message = "GitHub roles support staging and prod."
  }
}
variable "create_github_oidc_provider" {
  description = "False reuses the account's existing GitHub OIDC provider."
  type        = bool
  default     = false
}
variable "enable_credential_setup" {
  description = "Allow environment credential commissioning after reviewing the host IAM policies."
  type        = bool
  default     = false
  validation {
    condition     = !var.enable_credential_setup || length(var.provisioning) > 0
    error_message = "Credential setup requires bootstrap-owned bounded users in the provisioning map."
  }
}
variable "ssm_region" {
  description = "AWS region where application parameters are stored in Parameter Store."
  type        = string
  default     = "sa-east-1"
}
# Administrator-owned security setup. The operator cannot modify this role.
variable "operator_user_arn" {
  description = "Existing IAM user allowed to assume the BMH staging infrastructure role with MFA."
  type        = string
  default     = null
  validation {
    condition = var.operator_user_arn == null ? true : can(regex(
      "^arn:aws:iam::${var.aws_account_id}:user/[A-Za-z0-9+=,.@_/-]+$", var.operator_user_arn
    ))
    error_message = "Use an exact IAM user ARN from this account, without wildcards."
  }
  validation {
    condition = var.operator_user_arn == null || (
      contains(var.github_environments, "staging") && contains(keys(var.provisioning), "staging")
    )
    error_message = "Configure the staging foundation before enabling its operator role."
  }
}
# Bootstrap is operator-owned. Environment roles cannot edit these permissions.
variable "provisioning" {
  description = "Exact resource names for environments allowed to provision infrastructure."
  type = map(object({
    dns_record          = optional(object({ zone_id = string, name = string }))
    static_ip_name      = optional(string)
    host_policy_name    = string
    backup_policy_name  = string
    restore_policy_name = string
    backup_bucket_name  = optional(string)
    sns_topic_name      = string
    alarm_name_prefix   = string
  }))
  default = {}
  validation {
    condition = alltrue([for environment in keys(var.provisioning) :
      contains(var.github_environments, environment)
    ]) && (length(var.provisioning) == 0 || var.github_repository != null)
    error_message = "Provisioning requires a configured repository and a matching GitHub environment role."
  }
  validation {
    condition = alltrue(flatten([for config in values(var.provisioning) : [
      for name in [config.host_policy_name, config.backup_policy_name, config.restore_policy_name] : can(regex("^BMH-[A-Za-z0-9_-]+$", name))
    ]]))
    error_message = "Runtime policy names must start with BMH- and cannot overlap bootstrap policy names."
  }
  validation {
    condition = length(distinct(flatten([for config in values(var.provisioning) :
      [config.host_policy_name, config.backup_policy_name, config.restore_policy_name]
    ]))) == length(var.provisioning) * 3
    error_message = "Every runtime managed policy must belong to exactly one environment and user."
  }
  validation {
    condition = alltrue([for config in values(var.provisioning) :
      (config.static_ip_name == null || can(regex("^[A-Za-z0-9_-]+$", config.static_ip_name))) &&
      can(regex("^[A-Za-z0-9_-]+$", config.sns_topic_name)) &&
      can(regex("^[A-Za-z0-9_-]+$", config.alarm_name_prefix)) &&
      (config.backup_bucket_name == null || can(regex("^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$", config.backup_bucket_name)))
    ])
    error_message = "Use literal AWS resource names without wildcards."
  }
  validation {
    condition = alltrue([
      length(distinct(compact([for config in values(var.provisioning) : config.static_ip_name]))) == length(compact([for config in values(var.provisioning) : config.static_ip_name])),
      length(distinct([for config in values(var.provisioning) : config.sns_topic_name])) == length(var.provisioning),
      length(distinct([for config in values(var.provisioning) : config.alarm_name_prefix])) == length(var.provisioning),
      length(distinct(compact([for config in values(var.provisioning) : config.backup_bucket_name]))) == length(compact([for config in values(var.provisioning) : config.backup_bucket_name]))
    ])
    error_message = "Staging and production must not share static IPs, buckets, alert topics or alarm names."
  }

  validation {
    condition     = alltrue([for environment, config in var.provisioning : environment != "prod" || config.static_ip_name != null])
    error_message = "Production requires its existing static IP name; staging does not reserve an address."
  }
  validation {
    condition = alltrue([for config in values(var.provisioning) : config.dns_record == null ? true : (
      can(regex("^Z[A-Z0-9]+$", config.dns_record.zone_id)) &&
      can(regex("^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$", config.dns_record.name))
    )])
    error_message = "DNS grants require an exact zone ID and a normalized DNS name."
  }
  validation {
    condition = length(distinct([for config in values(var.provisioning) :
      "${config.dns_record.zone_id}/${config.dns_record.name}" if config.dns_record != null
    ])) == length([for config in values(var.provisioning) : config.dns_record if config.dns_record != null])
    error_message = "Each environment must own a different DNS record."
  }

}
