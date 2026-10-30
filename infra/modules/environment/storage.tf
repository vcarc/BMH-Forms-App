resource "aws_s3_bucket" "backups" {
  count  = var.enable_backups ? 1 : 0
  bucket = coalesce(var.backup_bucket_name, "${local.name_prefix}-backups-${data.aws_caller_identity.current.account_id}-${var.aws_region}")
  tags = {
    Name        = coalesce(var.backup_bucket_name, "${local.name_prefix}-backups-${data.aws_caller_identity.current.account_id}-${var.aws_region}")
    Environment = var.environment
  }
  force_destroy = false
  lifecycle {
    prevent_destroy = true
    precondition {
      condition     = can(regex("^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$", coalesce(var.backup_bucket_name, "${local.name_prefix}-backups-${data.aws_caller_identity.current.account_id}-${var.aws_region}")))
      error_message = "The backup bucket name must be a valid S3 bucket name."
    }
  }
}
resource "aws_s3_bucket_public_access_block" "backups" {
  count                   = var.enable_backups ? 1 : 0
  bucket                  = aws_s3_bucket.backups[0].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
resource "aws_s3_bucket_ownership_controls" "backups" {
  count  = var.enable_backups ? 1 : 0
  bucket = aws_s3_bucket.backups[0].id
  rule { object_ownership = "BucketOwnerEnforced" }
}
resource "aws_s3_bucket_versioning" "backups" {
  count  = var.enable_backups ? 1 : 0
  bucket = aws_s3_bucket.backups[0].id
  versioning_configuration { status = "Enabled" }
}
resource "aws_s3_bucket_server_side_encryption_configuration" "backups" {
  count  = var.enable_backups ? 1 : 0
  bucket = aws_s3_bucket.backups[0].id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
  }
}
resource "aws_s3_bucket_policy" "backups" {
  count  = var.enable_backups ? 1 : 0
  bucket = aws_s3_bucket.backups[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "DenyInsecureTransport"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [aws_s3_bucket.backups[0].arn, "${aws_s3_bucket.backups[0].arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
}
resource "aws_s3_bucket_lifecycle_configuration" "backups" {
  count      = var.enable_backups ? 1 : 0
  bucket     = aws_s3_bucket.backups[0].id
  depends_on = [aws_s3_bucket_versioning.backups]
  rule {
    id     = "mysql-backup-retention"
    status = "Enabled"
    filter { prefix = "mysql/" }
    expiration { days = var.backup_retention_days }
    noncurrent_version_expiration { noncurrent_days = 1 }
  }
  rule {
    id     = "mysql-backup-upload-cleanup"
    status = "Enabled"
    filter { prefix = "mysql/" }
    expiration { expired_object_delete_marker = true }
    abort_incomplete_multipart_upload { days_after_initiation = 1 }
  }
}
