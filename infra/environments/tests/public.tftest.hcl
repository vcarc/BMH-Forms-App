mock_provider "aws" {}
mock_provider "aws" { alias = "ssm" }

variables {
  environment           = "prod"
  synthetic_data        = false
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

run "without_synthetic_data_the_environment_is_public_https_with_no_ssh_addresses_and_reads_no_allow_list" {
  command = plan
  variables {
    instance_enabled = true
    app_parameters   = {}
  }
  assert {
    condition     = length(data.aws_ssm_parameter.allowed_cidrs) == 0
    error_message = "Without synthetic_data no allow-list may be read from Parameter Store."
  }
  assert {
    condition     = length(local.ssh_cidrs) == 0 && jsonencode(local.https_cidrs) == jsonencode(["0.0.0.0/0"])
    error_message = "Without synthetic_data the firewall must be public HTTPS with no SSH addresses."
  }
  assert {
    condition     = output.instance_enabled
    error_message = "With only its required values, the environment must plan one instance."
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

# Mock providers cannot import, so the imported settings are overridden: this proves only that asking for the imports is a valid plan
# (the for_each, the target addresses and the ids); that the real resources match is shown by the first real plan.
run "import_existing_with_application_settings_is_a_valid_plan" {
  command = plan
  override_resource {
    target = module.environment.aws_ssm_parameter.app
  }
  variables {
    instance_enabled = true
    import_existing  = true
  }
  assert {
    condition     = output.instance_enabled
    error_message = "Importing the existing settings must not stop the plan."
  }
}
