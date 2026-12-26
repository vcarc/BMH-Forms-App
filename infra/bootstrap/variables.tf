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
  validation {
    condition     = var.github_repository == null || (var.github_owner_id != null && var.github_repository_id != null)
    error_message = "Set github_owner_id and github_repository_id with github_repository (gh api repos/<owner>/<repository> --jq '.id, .owner.id')."
  }
}
variable "github_owner_id" {
  description = "Numeric GitHub ID of the repository owner. Required with github_repository: every GitHub role checks it."
  type        = string
  default     = null
  validation {
    condition     = var.github_owner_id == null || can(regex("^[0-9]+$", var.github_owner_id))
    error_message = "GitHub owner ID must contain digits only."
  }
}
variable "github_repository_id" {
  description = "Numeric GitHub repository ID. Required with github_repository: every GitHub role checks it."
  type        = string
  default     = null
  validation {
    condition     = var.github_repository_id == null || can(regex("^[0-9]+$", var.github_repository_id))
    error_message = "GitHub repository ID must contain digits only."
  }
}
variable "create_github_oidc_provider" {
  description = "False reuses the account's existing GitHub OIDC provider."
  type        = bool
  default     = false
}
variable "ssm_region" {
  description = "AWS region where application parameters are stored in Parameter Store."
  type        = string
  default     = "sa-east-1"
}
# Administrator-owned security setup. The operator cannot modify these roles.
variable "operator_user_arn" {
  description = "Existing IAM user allowed to assume the BMH infrastructure roles listed in operator_environments, with MFA."
  type        = string
  default     = null
  validation {
    condition = var.operator_user_arn == null ? true : can(regex(
      "^arn:aws:iam::${var.aws_account_id}:user/[A-Za-z0-9+=,.@_/-]+$", var.operator_user_arn
    ))
    error_message = "Use an exact IAM user ARN from this account, without wildcards."
  }
}
# Production is deliberately left out of the committed value: prod changes go through the
# pipeline (the production plan check and the GitHub Environment), never a person's workstation.
variable "operator_environments" {
  description = "Environments that get a human operator role (bmh-infra-<env>). Empty, or no operator_user_arn, means no operator resources."
  type        = set(string)
  default     = []
  validation {
    condition     = alltrue([for environment in var.operator_environments : contains(keys(var.environments), environment)])
    error_message = "Add each environment to environments before enabling its operator role."
  }
}
# Bootstrap is operator-owned. Environment roles cannot edit these permissions.
variable "environments" {
  description = "Environments allowed to provision infrastructure, by name. Resource names come from the bmh-<env>-<purpose> convention. static_ip_name names the Lightsail static IP that bootstrap allocates and owns (import one that already exists before applying); dns_record is the one A record the apply role may change. Write the same DNS record in the environment's own root."
  type = map(object({
    static_ip_name = optional(string)
    # Numeric GitHub IDs allowed to start a run that assumes this environment's apply and deploy roles. Empty means any actor.
    authorized_actor_ids = optional(set(string), [])
    dns_record = optional(object({
      zone_id = string
      name    = string
    }))
  }))
  default = {}
  validation {
    condition     = alltrue([for config in values(var.environments) : alltrue([for id in config.authorized_actor_ids : can(regex("^[0-9]+$", id))])])
    error_message = "authorized_actor_ids must be numeric GitHub user IDs (gh api users/<login> --jq .id)."
  }
  validation {
    condition     = alltrue([for environment in keys(var.environments) : can(regex("^[a-z0-9-]+$", environment))])
    error_message = "Environment names use lowercase letters, digits and hyphens: they become part of bmh-<env> AWS names."
  }
  validation {
    condition     = length(var.environments) == 0 || var.github_repository != null
    error_message = "Provisioning requires a configured repository: each environment gets its GitHub roles."
  }
  validation {
    condition     = alltrue([for config in values(var.environments) : config.static_ip_name == null || can(regex("^[A-Za-z0-9_-]+$", config.static_ip_name))])
    error_message = "Use a literal AWS static IP name without wildcards."
  }
  validation {
    condition     = length(distinct(compact([for config in values(var.environments) : config.static_ip_name]))) == length(compact([for config in values(var.environments) : config.static_ip_name]))
    error_message = "Environments must not share a static IP."
  }
  validation {
    condition = alltrue([for config in values(var.environments) : config.dns_record == null ? true : (
      can(regex("^Z[A-Z0-9]+$", config.dns_record.zone_id)) &&
      can(regex("^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$", config.dns_record.name))
    )])
    error_message = "DNS grants require an exact zone ID and a normalized DNS name."
  }
  validation {
    condition     = length(distinct([for config in values(var.environments) : "${config.dns_record.zone_id}/${config.dns_record.name}" if config.dns_record != null])) == length([for config in values(var.environments) : config.dns_record if config.dns_record != null])
    error_message = "Each environment must own a different DNS record."
  }
}
