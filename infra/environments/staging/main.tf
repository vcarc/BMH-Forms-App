# Staging is open only to the addresses a person keeps in Parameter Store (a StringList such as "203.0.113.10/32,198.51.100.0/24"),
# so a new address never needs a code change: update the parameter and run Infra Apply.
data "aws_ssm_parameter" "allowed_cidrs" {
  provider = aws.ssm
  name     = "/bmh/staging/allowed-cidrs"
}

locals {
  allowed_cidrs = [for cidr in split(",", data.aws_ssm_parameter.allowed_cidrs.insecure_value) : trimspace(cidr)]
}

module "environment" {
  source                   = "../../modules/environment"
  providers                = { aws = aws, aws.ssm = aws.ssm }
  environment              = "staging"
  enable_lightsail_connect = true
  instance_enabled         = var.instance_enabled
  aws_region               = var.aws_region
  ssm_region               = var.ssm_region
  instance_name            = var.instance_name
  availability_zone        = var.availability_zone
  blueprint_id             = var.blueprint_id
  bundle_id                = var.bundle_id
  ssh_key_pair_name        = var.ssh_key_pair_name
  ssh_cidrs                = local.allowed_cidrs
  https_cidrs              = local.allowed_cidrs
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
