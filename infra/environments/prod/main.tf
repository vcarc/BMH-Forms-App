# Production is public: SSH only through the Lightsail browser client (no address is allowed in), HTTPS from everywhere.
module "environment" {
  source                   = "../../modules/environment"
  providers                = { aws = aws, aws.ssm = aws.ssm }
  environment              = "prod"
  enable_lightsail_connect = true
  force_destroy            = false
  aws_region               = "us-east-1"
  ssm_region               = "sa-east-1"
  instance_name            = "bmh-prod"
  availability_zone        = "us-east-1a"
  blueprint_id             = "ubuntu_24_04"
  bundle_id                = "small_3_0"
  ssh_key_pair_name        = null
  ssh_cidrs                = []
  https_cidrs              = ["0.0.0.0/0"]
  metric_server            = "bmh-prod"
  domain                   = "forms.casadosinsights.com.br"
  app_parameters = {
    "db-user" = "bmh-db"
  }
}
