terraform {
  required_version = ">= 1.11.0, < 2.0.0"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
  # First run uses local state. After creating the bucket, add backend "s3" {}
  # in an ignored backend.tf and migrate this bootstrap state too (see README).
}
