terraform {
  required_version = ">= 1.11.0, < 2.0.0"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
  # Shared state bucket of the account, created by this configuration; the first run in a new account is described in infra/README.md.
  backend "s3" {
    bucket              = "bmh-terraform-state-128902946203-us-east-1"
    region              = "us-east-1"
    key                 = "bmh/bootstrap/terraform.tfstate"
    encrypt             = true
    use_lockfile        = true
    allowed_account_ids = ["128902946203"]
  }
}
