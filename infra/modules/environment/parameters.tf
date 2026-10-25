# Providers are separate because SSM and Lightsail live in different regions.
resource "aws_ssm_parameter" "app" {
  provider = aws.ssm
  for_each = var.app_parameters
  name     = "${local.app_prefix}/${each.key}"
  type     = "String"
  value    = each.value
  lifecycle { prevent_destroy = true }
}
resource "aws_ssm_parameter" "backup" {
  provider = aws.ssm
  for_each = var.enable_backups ? {
    bucket = aws_s3_bucket.backups[0].bucket
    region = var.aws_region
  } : {}
  name  = "${local.backup_prefix}/${each.key}"
  type  = "String"
  value = each.value
  lifecycle { prevent_destroy = true }
}
resource "aws_ssm_parameter" "secret" {
  provider         = aws.ssm
  for_each         = var.secret_versions
  name             = startswith(each.key, "backup/") ? "${local.backup_prefix}/${trimprefix(each.key, "backup/")}" : "${local.app_prefix}/${each.key}"
  type             = "SecureString"
  key_id           = "alias/aws/ssm"
  value_wo         = var.secret_values[each.key]
  value_wo_version = each.value
  lifecycle {
    prevent_destroy = true
    precondition {
      condition     = !startswith(each.key, "backup/") || var.enable_backups
      error_message = "Enable backups before managing backup credentials."
    }
  }
}
