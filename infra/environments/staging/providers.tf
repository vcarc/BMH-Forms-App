provider "aws" {
  region              = "us-east-1"
  allowed_account_ids = ["128902946203"]
  default_tags { tags = { Project = "BMH", Environment = "staging", ManagedBy = "Terraform" } }
}
provider "aws" {
  alias               = "ssm"
  region              = "sa-east-1"
  allowed_account_ids = ["128902946203"]
  default_tags { tags = { Project = "BMH", Environment = "staging", ManagedBy = "Terraform" } }
}
