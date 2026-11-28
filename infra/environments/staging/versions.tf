terraform {
  required_version = ">= 1.11.0, < 2.0.0"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
  # Shared state bucket of the account (created by infra/bootstrap); each environment has its own state key.
  backend "s3" {
    bucket       = "bmh-terraform-state-128902946203-us-east-1"
    key          = "bmh/staging/terraform.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
  }
}
