# Staging inputs. Keep instance_enabled false: the pipeline sets it per action. ssh_cidrs and https_cidrs are not stored here:
# the pipeline takes them from the STAGING_ALLOWED_CIDRS repository variable (TF_VAR_ssh_cidrs and TF_VAR_https_cidrs locally).

aws_account_id           = "128902946203"
aws_region               = "us-east-1"
ssm_region               = "sa-east-1"
manage_environment       = true
instance_name            = "bmh-staging"
availability_zone        = "us-east-1a"
blueprint_id             = "ubuntu_22_04"
bundle_id                = "small_3_0"
ssh_key_pair_name        = null
ip_address_type          = "ipv4"
instance_enabled         = false
enable_backups           = false
enable_backup_monitoring = false
enable_logging           = true
metric_server            = "bmh-staging"
dns_record = {
  zone_id = "Z040567839JI8VB7FWVGY"
  name    = "staging-forms.casadosinsights.com.br"
}
app_parameters = {
  domain    = "staging-forms.casadosinsights.com.br"
  "db-user" = "bmh_user"
}
secret_versions = {}
