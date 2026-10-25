variable "environment" {
  type = string
  validation {
    condition     = contains(["staging", "prod"], var.environment)
    error_message = "Environment must be staging or prod."
  }
}
variable "aws_region" { type = string }
variable "ssm_region" { type = string }
variable "instance_name" { type = string }
variable "availability_zone" { type = string }
variable "blueprint_id" { type = string }
variable "bundle_id" { type = string }
variable "ssh_key_pair_name" { type = string }
variable "ssh_cidrs" {
  type = set(string)
  validation {
    condition = length(var.ssh_cidrs) > 0 && alltrue([
      for cidr in var.ssh_cidrs : can(cidrnetmask(cidr)) && cidr != "0.0.0.0/0"
    ])
    error_message = "Provide restricted IPv4 SSH CIDRs; world-open SSH is forbidden."
  }
}
variable "https_cidrs" {
  type = set(string)
  validation {
    condition     = length(var.https_cidrs) > 0 && alltrue([for cidr in var.https_cidrs : can(cidrnetmask(cidr))])
    error_message = "Enter the IPv4 CIDRs allowed to use HTTPS."
  }
}
variable "static_ip_name" {
  type    = string
  default = null
}
variable "host_user_name" { type = string }
variable "host_policy_name" { type = string }
variable "backup_user_name" { type = string }
variable "backup_policy_name" { type = string }
variable "restore_user_name" { type = string }
variable "restore_policy_name" { type = string }
variable "enable_backups" {
  type    = bool
  default = false
}
variable "backup_bucket_name" {
  type     = string
  default  = null
  nullable = true
}
variable "backup_retention_days" {
  type    = number
  default = 7
  validation {
    condition     = var.backup_retention_days >= 1 && floor(var.backup_retention_days) == var.backup_retention_days
    error_message = "Retention must be a positive integer number of days."
  }
}
variable "enable_backup_monitoring" {
  type    = bool
  default = false
}
variable "metric_server" { type = string }
variable "sns_topic_name" { type = string }
variable "alarm_name_prefix" { type = string }
variable "alert_email" {
  type      = string
  default   = null
  nullable  = true
  sensitive = true
}
# Relative application parameter names only. Never put secret values here.
variable "app_parameters" {
  type    = map(string)
  default = {}
  validation {
    condition = alltrue([for name in keys(var.app_parameters) : contains([
      "db-user", "domain", "mail-server", "mail-sender", "recaptcha-site-key"
    ], name)])
    error_message = "Only the documented non-secret application parameters are allowed."
  }
}
# Keys/version numbers are normal metadata. Values travel separately and ephemerally.
variable "secret_versions" {
  type    = map(number)
  default = {}
  validation {
    condition = alltrue([for name, version in var.secret_versions :
      contains(["secret-key", "db-password", "db-root-password", "redis-password",
        "mail-username", "mail-password", "recaptcha-secret-key", "aws-access-key",
      "aws-secret-key", "deployment-token", "backup/aws-access-key", "backup/aws-secret-key"], name)
      && version >= 1 && floor(version) == version
    ])
    error_message = "Use supported secret names and positive integer rotation versions."
  }
}
variable "secret_values" {
  type      = map(string)
  default   = null
  sensitive = true
  ephemeral = true
}

# Match the live address type when importing an existing instance.
variable "ip_address_type" {
  type    = string
  default = "ipv4"
  validation {
    condition     = contains(["ipv4", "dualstack"], var.ip_address_type)
    error_message = "Choose ipv4 or dualstack; IPv6-only is not supported by the deployment scripts."
  }
}
variable "ssh_ipv6_cidrs" {
  type    = set(string)
  default = []
  validation {
    condition     = alltrue([for cidr in var.ssh_ipv6_cidrs : can(cidrhost(cidr, 0)) && strcontains(cidr, ":") && cidr != "::/0"])
    error_message = "Use restricted IPv6 SSH CIDRs, never ::/0."
  }
}
variable "https_ipv6_cidrs" {
  type    = set(string)
  default = []
  validation {
    condition     = alltrue([for cidr in var.https_ipv6_cidrs : can(cidrhost(cidr, 0)) && strcontains(cidr, ":")])
    error_message = "Provide valid IPv6 HTTPS CIDRs."
  }
}

variable "enable_logging" {
  description = "Create environment log groups and grant the host write access."
  type        = bool
  default     = false
}

variable "permissions_boundaries" {
  description = "Runtime permission ceilings from the operator-owned bootstrap outputs."
  type        = map(string)
  default     = {}
  validation {
    condition = alltrue([for kind, arn in var.permissions_boundaries :
      arn == "arn:${data.aws_partition.current.partition}:iam::${data.aws_caller_identity.current.account_id}:policy/bmh-${var.environment}-${kind == "host" ? "app" : kind}-boundary"
    ])
    error_message = "Runtime boundaries must match this account, environment and user type."
  }
  validation {
    condition = alltrue([for name, arn in var.permissions_boundaries :
      contains(["host", "backup", "restore"], name) && can(regex("^arn:aws:iam::[0-9]{12}:policy/bmh-(staging|prod)-(app|backup|restore)-boundary$", arn))
    ])
    error_message = "Use the runtime boundary ARNs returned by bootstrap."
  }
}

variable "dns_record" {
  description = "Optional A record in an existing public Route 53 zone. Import an existing record before enabling it."
  type = object({
    zone_id = string
    name    = string
  })
  default = null
  validation {
    condition = var.dns_record == null ? true : (
      can(regex("^Z[A-Z0-9]+$", var.dns_record.zone_id)) &&
      can(regex("^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$", var.dns_record.name))
    )
    error_message = "Use a hosted zone ID and a lowercase DNS name without wildcards or a trailing dot."
  }
}

variable "instance_enabled" {
  description = "Keep durable configuration while creating or removing the staging server."
  type        = bool
  default     = true
  validation {
    condition     = var.environment != "prod" || var.instance_enabled
    error_message = "Production cannot be disabled through the staging lifecycle."
  }
}
variable "staging_expires_at" {
  description = "UTC deadline for disposable staging, set by its reviewed plan."
  type        = string
  default     = null
  validation {
    condition     = var.staging_expires_at == null ? true : can(regex("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$", var.staging_expires_at)) && can(formatdate("YYYY", var.staging_expires_at))
    error_message = "Use a UTC timestamp such as 2030-01-01T12:00:00Z."
  }
}
