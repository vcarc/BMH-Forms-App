# Staging is open only to the addresses a person keeps in Parameter Store (a StringList such as
# "203.0.113.10/32,198.51.100.0/24"), so a new address never needs a code change: update the parameter and run Infra Apply.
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
  force_destroy            = true
  aws_region               = "us-east-1"
  ssm_region               = "sa-east-1"
  instance_name            = "bmh-staging"
  availability_zone        = "us-east-1a"
  blueprint_id             = "ubuntu_24_04"
  bundle_id                = "small_3_0"
  ssh_key_pair_name        = null
  ssh_cidrs                = local.allowed_cidrs
  https_cidrs              = local.allowed_cidrs
  metric_server            = "bmh-staging"
  dns_record = {
    zone_id = "Z040567839JI8VB7FWVGY"
    name    = "staging-forms.casadosinsights.com.br"
  }
  app_parameters = {
    domain    = "staging-forms.casadosinsights.com.br"
    "db-user" = "bmh_user"
  }
}
