mock_provider "aws" {
  mock_data "aws_caller_identity" { defaults = { account_id = "000000000000" } }
  mock_data "aws_partition" { defaults = { partition = "aws" } }
  mock_resource "aws_iam_policy" { defaults = { arn = "arn:aws:iam::000000000000:policy/synthetic-policy" } }
  mock_resource "aws_lightsail_instance" { defaults = { public_ip_address = "203.0.113.20" } }
  mock_resource "aws_s3_bucket" { defaults = { arn = "arn:aws:s3:::synthetic-backup-bucket" } }
  mock_resource "aws_sns_topic" { defaults = { arn = "arn:aws:sns:us-east-1:000000000000:synthetic-alerts" } }
}
mock_provider "aws" {
  alias = "ssm"
  # The allow-list is a Parameter Store StringList; spaces after the commas must not matter.
  mock_data "aws_ssm_parameter" { defaults = { insecure_value = "203.0.113.10/32, 198.51.100.0/24", value = "operator@example.test" } }
}

variables {
  environment           = "staging"
  dns_record            = null
  synthetic_data        = true
  instance_enabled      = false
  aws_account_id        = "000000000000"
  aws_region            = "us-east-1"
  ssm_region            = "sa-east-1"
  instance_name         = "bmh-staging"
  availability_zone     = "us-east-1a"
  blueprint_id          = "ubuntu_24_04"
  bundle_id             = "small_3_0"
  ssh_key_pair_name     = "YOUR_LIGHTSAIL_KEY_PAIR"
  backup_retention_days = 7
  metric_server         = "bmh-staging"
  app_parameters = {
    domain  = "staging.example.com"
    db-user = "bmh_user"
  }

}
run "synthetic_data_opens_the_environment_only_to_the_addresses_in_parameter_store" {
  command = plan
  variables { instance_enabled = true }
  assert {
    condition     = length(data.aws_ssm_parameter.allowed_cidrs) == 1
    error_message = "With synthetic_data the allow-list must be read from Parameter Store."
  }
  assert {
    condition     = jsonencode(local.allowed_cidrs) == jsonencode(["203.0.113.10/32", "198.51.100.0/24"])
    error_message = "The allowed addresses must be read from Parameter Store, split on commas and trimmed."
  }
  assert {
    condition     = jsonencode(local.ssh_cidrs) == jsonencode(local.allowed_cidrs) && jsonencode(local.https_cidrs) == jsonencode(local.allowed_cidrs)
    error_message = "SSH and HTTPS must both be limited to the allow-list."
  }
}

# These apply operations use provider mocks only; no AWS API is available.
run "create_disposable_staging" {
  command = apply
  variables {
    instance_enabled = true
    app_parameters   = {}
  }
  assert {
    condition     = output.instance_enabled && output.instance_name == "bmh-staging"
    error_message = "Disposable staging must start without a reserved static IP."
  }
  assert {
    condition     = !output.host_configuration.bmh_dns_managed && output.host_configuration.bmh_address == "203.0.113.20"
    error_message = "Without a dns_record the host keeps the placeholder certificate, and the address is the instance's."
  }
  assert {
    condition     = output.host_configuration.bmh_synthetic_data
    error_message = "Staging holds only synthetic data and must tell the host so."
  }
}
run "remove_compute_keep_foundation" {
  command = apply
  variables {
    instance_enabled = false
    app_parameters   = {}
  }
  assert {
    condition     = !output.instance_enabled && output.instance_name == null
    error_message = "Cleanup must remove staging compute and keep the foundation."
  }
}
run "recreate_after_cleanup" {
  command = apply
  variables {
    instance_enabled = true
    app_parameters   = {}
  }
  assert {
    condition     = output.instance_enabled && output.instance_name == "bmh-staging"
    error_message = "The same foundation must support another disposable staging session."
  }
}
