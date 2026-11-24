module "environment" {
  source                   = "../../modules/environment"
  providers                = { aws = aws, aws.ssm = aws.ssm }
  environment              = "prod"
  enable_lightsail_connect = true
  instance_enabled         = var.instance_enabled
  aws_region               = var.aws_region
  ssm_region               = var.ssm_region
  instance_name            = var.instance_name
  availability_zone        = var.availability_zone
  blueprint_id             = var.blueprint_id
  bundle_id                = var.bundle_id
  ssh_key_pair_name        = var.ssh_key_pair_name
  # Production is public: SSH only through the Lightsail browser client (no address is allowed in), HTTPS from everywhere.
  ssh_cidrs             = []
  https_cidrs           = ["0.0.0.0/0"]
  static_ip_name        = var.static_ip_name
  backup_retention_days = var.backup_retention_days
  log_retention_days    = var.log_retention_days
  metric_server         = var.metric_server
  synthetic_data        = var.synthetic_data
  dns_record            = var.dns_record
  app_parameters        = var.app_parameters
}

# Adopt what already exists, so the first apply changes none of it: the application settings in Parameter Store
# (their values must stay as they are) and, once dns_record is set, the A record.
import {
  for_each = var.app_parameters
  to       = module.environment.aws_ssm_parameter.app[each.key]
  id       = "/bmh/prod/${each.key}"
}
import {
  for_each = var.dns_record != null && var.instance_enabled ? { record = var.dns_record } : {}
  to       = module.environment.aws_route53_record.app[0]
  id       = "${each.value.zone_id}_${each.value.name}_A"
}
