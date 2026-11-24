# With synthetic_data the environment is open only to the addresses a person keeps in Parameter Store (a StringList such as
# "203.0.113.10/32,198.51.100.0/24"), so a new address never needs a code change: update the parameter and run Infra Apply.
# Without it the environment is public: SSH only through the Lightsail browser client (no address is allowed in), HTTPS from everywhere.
data "aws_ssm_parameter" "allowed_cidrs" {
  count    = var.synthetic_data ? 1 : 0
  provider = aws.ssm
  name     = "/bmh/${var.environment}/allowed-cidrs"
}

locals {
  allowed_cidrs = var.synthetic_data ? [for cidr in split(",", data.aws_ssm_parameter.allowed_cidrs[0].insecure_value) : trimspace(cidr)] : []
  ssh_cidrs     = local.allowed_cidrs
  https_cidrs   = var.synthetic_data ? local.allowed_cidrs : ["0.0.0.0/0"]
}

module "environment" {
  source                   = "../modules/environment"
  providers                = { aws = aws, aws.ssm = aws.ssm }
  environment              = var.environment
  enable_lightsail_connect = true
  instance_enabled         = var.instance_enabled
  aws_region               = var.aws_region
  ssm_region               = var.ssm_region
  instance_name            = var.instance_name
  availability_zone        = var.availability_zone
  blueprint_id             = var.blueprint_id
  bundle_id                = var.bundle_id
  ssh_key_pair_name        = var.ssh_key_pair_name
  ssh_cidrs                = local.ssh_cidrs
  https_cidrs              = local.https_cidrs
  static_ip_name           = var.static_ip_name
  backup_retention_days    = var.backup_retention_days
  log_retention_days       = var.log_retention_days
  metric_server            = var.metric_server
  synthetic_data           = var.synthetic_data
  dns_record               = var.dns_record
  app_parameters           = var.app_parameters
}

# The module used to be switched on with a count. Remove this block once the first apply after this change has recorded the move.
moved {
  from = module.environment[0]
  to   = module.environment
}

# The staging server used to be a separate resource. Remove this block once the first apply after this change has recorded the move.
moved {
  from = module.environment.aws_lightsail_instance.staging
  to   = module.environment.aws_lightsail_instance.app
}

# With import_existing they adopt what already exists, so the first apply changes none of it: the application settings in
# Parameter Store (their values must stay as they are) and, once dns_record is set, the A record. The blocks stay: they do nothing while import_existing is false.
# Set import_existing = true only for the first apply of an environment whose resources already exist, then back to false.
import {
  for_each = var.import_existing ? var.app_parameters : {}
  to       = module.environment.aws_ssm_parameter.app[each.key]
  id       = "/bmh/${var.environment}/${each.key}"
}
import {
  for_each = var.import_existing && var.dns_record != null && var.instance_enabled ? { record = var.dns_record } : {}
  to       = module.environment.aws_route53_record.app[0]
  id       = "${each.value.zone_id}_${each.value.name}_A"
}
