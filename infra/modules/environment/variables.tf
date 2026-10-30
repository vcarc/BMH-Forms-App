variable "environment" {
  description = "Environment this module serves: staging or prod. It sets names, tags and the permission boundaries the module expects."
  type        = string
  validation {
    condition     = contains(["staging", "prod"], var.environment)
    error_message = "Environment must be staging or prod."
  }
}
variable "aws_region" {
  description = "AWS region for the workload: Lightsail, logs, alarms and backups."
  type        = string
}
variable "ssm_region" {
  description = "AWS region where application parameters are stored in Parameter Store."
  type        = string
}
variable "instance_name" {
  description = "Name of the Lightsail instance."
  type        = string
}
variable "availability_zone" {
  description = "Availability zone of the Lightsail instance, such as us-east-1a."
  type        = string
}
variable "blueprint_id" {
  description = "Lightsail blueprint (operating system image) for the instance, such as ubuntu_22_04."
  type        = string
}
variable "bundle_id" {
  description = "Lightsail bundle (instance size and price) for the instance, such as small_3_0."
  type        = string
}
variable "ssh_key_pair_name" {
  description = "Name of an existing Lightsail key pair for the instance, or null for the Lightsail default key pair."
  type        = string
}
variable "ssh_cidrs" {
  description = "IPv4 CIDRs allowed to reach SSH. Empty lists and world-open ranges are rejected."
  type        = set(string)
  validation {
    condition = length(var.ssh_cidrs) > 0 && alltrue([
      for cidr in var.ssh_cidrs : can(cidrnetmask(cidr)) && cidr != "0.0.0.0/0"
    ])
    error_message = "Provide restricted IPv4 SSH CIDRs; world-open SSH is forbidden."
  }
}
variable "https_cidrs" {
  description = "IPv4 CIDRs allowed to reach HTTPS."
  type        = set(string)
  validation {
    condition     = length(var.https_cidrs) > 0 && alltrue([for cidr in var.https_cidrs : can(cidrnetmask(cidr))])
    error_message = "Enter the IPv4 CIDRs allowed to use HTTPS."
  }
}
variable "static_ip_name" {
  description = "Name of the Lightsail static IP to attach, or null when the instance keeps its own public address (as staging does)."
  type        = string
  default     = null
}
variable "host_user_name" {
  description = "Existing IAM user that the application host runs as."
  type        = string
}
variable "host_policy_name" {
  description = "Name of the IAM policy that gives the host user Parameter Store access. Defaults to a generated name."
  type        = string
  default     = null
}
variable "backup_user_name" {
  description = "Existing IAM user that writes database backups."
  type        = string
}
variable "backup_policy_name" {
  description = "Name of the IAM policy that lets the backup user write to the backup bucket. Defaults to a generated name."
  type        = string
  default     = null
}
variable "restore_user_name" {
  description = "Existing IAM user that restores database backups."
  type        = string
}
variable "restore_policy_name" {
  description = "Name of the IAM policy that lets the restore user read from the backup bucket. Defaults to a generated name."
  type        = string
  default     = null
}
variable "enable_backups" {
  description = "Create the backup bucket and give the backup and restore users access to it."
  type        = bool
  default     = false
}
variable "backup_bucket_name" {
  description = "Name of the S3 bucket that holds database backups. Needed when backups are enabled."
  type        = string
  default     = null
  nullable    = true
}
variable "backup_retention_days" {
  description = "Number of days to keep backups before they expire."
  type        = number
  default     = 7
  validation {
    condition     = var.backup_retention_days >= 1 && floor(var.backup_retention_days) == var.backup_retention_days
    error_message = "Retention must be a positive integer number of days."
  }
}
variable "enable_backup_monitoring" {
  description = "Create the alarms and SNS topic that report missing or failed backups."
  type        = bool
  default     = false
}
variable "metric_server" {
  description = "Server name used as the Server dimension of backup metrics and alarms."
  type        = string
}
variable "sns_topic_name" {
  description = "Name of the SNS topic for backup alerts. Defaults to a generated name."
  type        = string
  default     = null
}
variable "alarm_name_prefix" {
  description = "Prefix for the backup alarm names. Defaults to a generated prefix."
  type        = string
  default     = null
}
variable "alert_email" {
  description = "Email address subscribed to backup alerts, or null for no subscription. Used only when backups are enabled."
  type        = string
  default     = null
  nullable    = true
  sensitive   = true
}
# Relative application parameter names only. Never put secret values here.
variable "app_parameters" {
  description = "Non-secret application settings written to Parameter Store, by relative name. Never put secret values here."
  type        = map(string)
  default     = {}
  validation {
    condition = alltrue([for name in keys(var.app_parameters) : contains([
      "db-user", "domain", "mail-server", "mail-sender", "recaptcha-site-key"
    ], name)])
    error_message = "Only the documented non-secret application parameters are allowed."
  }
}
# Keys/version numbers are normal metadata. Values travel separately and ephemerally.
variable "secret_versions" {
  description = "Rotation version of each externally supplied secret, by name. The values travel separately and are never stored in these inputs."
  type        = map(number)
  default     = {}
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
  description = "Secret values to write to Parameter Store during this run only. They are ephemeral and never stored in state."
  type        = map(string)
  default     = null
  sensitive   = true
  ephemeral   = true
}

# Match the live address type when importing an existing instance.
variable "ip_address_type" {
  description = "Lightsail address type: ipv4 or dualstack. Match the live instance when importing it."
  type        = string
  default     = "ipv4"
  validation {
    condition     = contains(["ipv4", "dualstack"], var.ip_address_type)
    error_message = "Choose ipv4 or dualstack; IPv6-only is not supported by the deployment scripts."
  }
}
variable "ssh_ipv6_cidrs" {
  description = "IPv6 CIDRs allowed to reach SSH. World-open ranges are rejected."
  type        = set(string)
  default     = []
  validation {
    condition     = alltrue([for cidr in var.ssh_ipv6_cidrs : can(cidrhost(cidr, 0)) && strcontains(cidr, ":") && cidr != "::/0"])
    error_message = "Use restricted IPv6 SSH CIDRs, never ::/0."
  }
}
variable "https_ipv6_cidrs" {
  description = "IPv6 CIDRs allowed to reach HTTPS."
  type        = set(string)
  default     = []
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

variable "log_retention_days" {
  description = "Days to keep application logs in CloudWatch. Must be a retention period CloudWatch accepts."
  type        = number
  default     = 7
  validation {
    condition     = contains([1, 3, 5, 7, 14, 30, 60, 90, 120, 150, 180, 365, 400, 545, 731, 1096, 1827, 2192, 2557, 2922, 3288, 3653], var.log_retention_days)
    error_message = "Use a log retention period that CloudWatch Logs supports, such as 7, 14, 30 or 90 days."
  }
}

variable "enable_lightsail_connect" {
  description = "Let the Lightsail browser SSH client through the SSH firewall rule. Only staging uses it."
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
