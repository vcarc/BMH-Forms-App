# Providers are separate because SSM and Lightsail live in different regions.
resource "aws_ssm_parameter" "app" {
  provider = aws.ssm
  for_each = merge(var.app_parameters, var.domain == null ? {} : { domain = var.domain })
  name     = "${local.app_prefix}/${each.key}"
  type     = "String"
  value    = each.value
}
resource "aws_ssm_parameter" "backup" {
  provider = aws.ssm
  for_each = {
    bucket = aws_s3_bucket.backups.bucket
    region = var.aws_region
  }
  name  = "${local.backup_prefix}/${each.key}"
  type  = "String"
  value = each.value
}
