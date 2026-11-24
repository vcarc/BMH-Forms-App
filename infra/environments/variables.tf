variable "environment" {
  description = "Name of the environment, such as staging or prod. It names the Parameter Store path /bmh/<environment>/, the resources and the Environment tag."
  type        = string
  validation {
    condition     = can(regex("^[a-z0-9-]+$", var.environment))
    error_message = "Use lowercase letters, digits and hyphens only."
  }
}
variable "import_existing" {
  description = "True only for the first apply of an environment whose application settings and DNS record already exist: they are imported so nothing is changed. Set it back to false once that apply is done; the import blocks in main.tf stay and do nothing while it is false."
  type        = bool
  default     = false
}
variable "aws_account_id" {
  description = "12-digit AWS account ID. The providers refuse to run in any other account."
  type        = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "Enter a 12-digit AWS account ID."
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
variable "backup_retention_days" {
  description = "Number of days to keep backups before they expire."
  type        = number
  default     = 35
}
variable "metric_server" {
  description = "Server name used as the Server dimension of backup metrics and alarms."
  type        = string
}
variable "app_parameters" {
  description = "Non-secret application settings written to Parameter Store, by relative name. Never put secret values here."
  type        = map(string)
  default     = {}
}

variable "log_retention_days" {
  description = "Days to keep application logs in CloudWatch. Must be a retention period CloudWatch accepts."
  type        = number
  default     = 7
}

variable "synthetic_data" {
  description = "True when the environment holds only synthetic data. The firewall follows it: the addresses in /bmh/<env>/allowed-cidrs when true, public HTTPS with no SSH addresses when false. The pipeline may destroy it, its apply role gets lightsail:DeleteInstance, its plan and apply roles may read /bmh/<env>/allowed-cidrs and the failure diagnostics may print its application logs."
  type        = bool
  default     = false
}

variable "dns_record" {
  description = "Optional A record in an existing public Route 53 zone. Import an existing record before enabling it."
  type = object({
    zone_id = string
    name    = string
  })
  default = null
}

variable "instance_enabled" {
  description = "Whether the server and its DNS record, ports and alarms exist. True is the real state; only the Destroy action passes false to keep durable configuration while removing the server."
  type        = bool
  default     = true
}
variable "static_ip_name" {
  description = "Name of the Lightsail static IP to attach, or null when this environment has no static IP."
  type        = string
  default     = null
}
