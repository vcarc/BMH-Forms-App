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
  description = "Lightsail blueprint (operating system image) for the instance, such as ubuntu_24_04."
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
  description = "IPv4 CIDRs allowed to reach SSH. World-open ranges are rejected, and the list may be empty only when the Lightsail browser SSH client is enabled."
  type        = set(string)
  validation {
    condition = (length(var.ssh_cidrs) > 0 || var.enable_lightsail_connect) && alltrue([
      for cidr in var.ssh_cidrs : can(cidrnetmask(cidr)) && cidr != "0.0.0.0/0"
    ])
    error_message = "Provide restricted IPv4 SSH CIDRs (or enable the Lightsail browser SSH client); world-open SSH is forbidden."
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
  description = "Name of the Lightsail static IP to attach, or null while the instance keeps its own public address."
  type        = string
  default     = null
}
variable "backup_retention_days" {
  description = "Number of days to keep backups before they expire."
  type        = number
  default     = 35
  validation {
    condition     = var.backup_retention_days >= 1 && floor(var.backup_retention_days) == var.backup_retention_days
    error_message = "Retention must be a positive integer number of days."
  }
}
variable "metric_server" {
  description = "Server name used as the Server dimension of backup metrics and alarms."
  type        = string
}
variable "domain" {
  description = "Public DNS name of the environment, written once here: it becomes the domain parameter and, with dns_record, the A record. Null while the environment has none."
  type        = string
  default     = null
  validation {
    condition     = var.domain == null ? true : can(regex("^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$", var.domain))
    error_message = "Use a lowercase DNS name without wildcards or a trailing dot."
  }
}
# Relative application parameter names only. Never put secret values here.
variable "app_parameters" {
  description = "Non-secret application settings written to Parameter Store, by relative name. Never put secret values here."
  type        = map(string)
  default     = {}
  validation {
    condition = alltrue([for name in keys(var.app_parameters) : contains([
      "db-user"
    ], name)])
    error_message = "Only the documented non-secret application parameters are allowed."
  }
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
  description = "Let the Lightsail browser SSH client through the SSH firewall rule."
  type        = bool
  default     = false
}

variable "force_destroy" {
  description = "Whether destroying the environment also deletes the backups inside its backup bucket. True only for a disposable environment such as staging."
  type        = bool
}

variable "dns_record" {
  description = "Optional A record for var.domain in an existing public Route 53 zone, with its TTL in seconds. Import an existing record before enabling it."
  type = object({
    zone_id = string
    ttl     = optional(number, 300)
  })
  default = null
  validation {
    condition     = var.dns_record == null ? true : (can(regex("^Z[A-Z0-9]+$", var.dns_record.zone_id)) && var.domain != null)
    error_message = "Use a hosted zone ID, and set domain: the record is the domain's."
  }
}
