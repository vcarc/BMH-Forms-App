terraform {
  required_version = ">= 1.11.0, < 2.0.0"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
  # First run uses local state. After creating the bucket, add backend "s3" {}
  # in an ignored backend.tf and migrate this bootstrap state too (see README).
}
variable "aws_account_id" {
  type = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "Enter a 12-digit AWS account ID."
  }
}
variable "state_bucket_name" {
  type    = string
  default = null
  validation {
    condition     = var.state_bucket_name == null || can(regex("^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$", var.state_bucket_name))
    error_message = "The state bucket name must be a valid S3 bucket name."
  }
}
variable "aws_region" {
  type    = string
  default = "us-east-1"
}
locals {
  # Bootstrap owns the shared state bucket; environment labels belong in state keys.
  state_bucket_name = coalesce(var.state_bucket_name, "bmh-terraform-state-${var.aws_account_id}-${var.aws_region}")
}
provider "aws" {
  region              = var.aws_region
  allowed_account_ids = [var.aws_account_id]
  default_tags { tags = { Project = "BMH", Purpose = "TerraformState", ManagedBy = "Terraform" } }
}
resource "aws_s3_bucket" "state" {
  bucket        = local.state_bucket_name
  force_destroy = false
  lifecycle { prevent_destroy = true }
}
resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
resource "aws_s3_bucket_ownership_controls" "state" {
  bucket = aws_s3_bucket.state.id
  rule { object_ownership = "BucketOwnerEnforced" }
}
resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id
  versioning_configuration { status = "Enabled" }
}
resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
  }
}
resource "aws_s3_bucket_policy" "state" {
  bucket = aws_s3_bucket.state.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Sid       = "DenyInsecureTransport"
    Effect    = "Deny"
    Principal = "*"
    Action    = "s3:*"
    Resource  = [aws_s3_bucket.state.arn, "${aws_s3_bucket.state.arn}/*"]
    Condition = { Bool = { "aws:SecureTransport" = "false" } }
  }] })
}
output "state_bucket_name" { value = aws_s3_bucket.state.bucket }

# This rule cannot expire Terraform state or its versions.
resource "aws_s3_bucket_lifecycle_configuration" "certificates" {
  bucket     = aws_s3_bucket.state.id
  depends_on = [aws_s3_bucket_versioning.state]
  rule {
    id     = "staging-certificate-cache"
    status = "Enabled"
    filter { prefix = "bmh/staging/certificates/" }
    expiration { days = 100 }
    noncurrent_version_expiration { noncurrent_days = 7 }
  }
}
