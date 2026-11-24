mock_provider "aws" {}
mock_provider "aws" { alias = "ssm" }

variables {
  aws_account_id        = "000000000000"
  aws_region            = "us-east-1"
  ssm_region            = "sa-east-1"
  instance_name         = "bmh-prod"
  availability_zone     = "us-east-1a"
  blueprint_id          = "ubuntu_24_04"
  bundle_id             = "small_3_0"
  ssh_key_pair_name     = "YOUR_LIGHTSAIL_KEY_PAIR"
  static_ip_name        = null
  backup_retention_days = 7
  metric_server         = "bmh-prod"
  app_parameters = {
    domain  = "app.example.com"
    db-user = "bmh_user"
  }
}
# Mock providers cannot import, so this plan sets no settings to adopt. The imports are shown by the first real plan; what a named static IP
# and a DNS record do is covered by the module tests.
run "prod_with_only_its_required_values_has_one_instance_does_not_manage_dns_and_is_not_synthetic" {
  command = plan
  variables {
    instance_enabled = true
    app_parameters   = {}
  }
  assert {
    condition     = output.instance_enabled
    error_message = "With only its required values, prod must plan one instance."
  }
  assert {
    condition     = !output.host_configuration.bmh_dns_managed
    error_message = "Without a DNS record the host is told it does not manage DNS, so it keeps the placeholder certificate."
  }
  assert {
    condition     = !output.host_configuration.bmh_synthetic_data
    error_message = "An environment given no synthetic_data value must not be treated as holding only synthetic data."
  }
}
