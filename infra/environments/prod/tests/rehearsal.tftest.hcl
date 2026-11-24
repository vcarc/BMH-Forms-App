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
run "the_rehearsal_takes_no_static_ip_and_starts_with_no_dns_record" {
  command = plan
  variables {
    instance_enabled = true
    app_parameters   = {}
  }
  assert {
    condition     = output.instance_enabled
    error_message = "The production server must be planned with the rehearsal settings."
  }
  assert {
    condition     = !output.host_configuration.bmh_dns_managed
    error_message = "The rehearsal manages no DNS record, so the host keeps the placeholder certificate."
  }
}
