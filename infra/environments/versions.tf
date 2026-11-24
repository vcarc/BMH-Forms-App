terraform {
  required_version = ">= 1.11.0, < 2.0.0"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
  # Shared state bucket of the account (created by infra/bootstrap). The key is not set here: each environment has its own state, so init must run with
  # -reconfigure -backend-config=key=bmh/<environment>/terraform.tfstate.
  backend "s3" {
    bucket       = "bmh-terraform-state-128902946203-us-east-1"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
  }
}
