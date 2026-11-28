data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}
locals {
  # Every name is derived from the environment (patterns: see infra/bootstrap/provisioning.tf). The service IAM users and their
  # policies are owned by bootstrap, never by this module.
  name_prefix   = "bmh-${var.environment}"
  app_prefix    = "/bmh/${var.environment}"
  backup_prefix = "/bmh/backup/${var.environment}"
  # The "-an" suffix is S3's account-regional namespace: only this account can ever create (or re-create) a bucket with this name.
  backup_bucket_name = "${local.name_prefix}-backups-${data.aws_caller_identity.current.account_id}-${var.aws_region}-an"
}
