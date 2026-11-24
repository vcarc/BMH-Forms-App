# Bootstrap inputs: the account's trust boundary (state bucket, GitHub OIDC roles, service identities, operator role).
# Reviewed, nonsecret configuration. The operator applies it from a workstation; the pipeline never does.

aws_account_id    = "128902946203"
state_bucket_name = "bmh-terraform-state-128902946203-us-east-1"
aws_region        = "us-east-1"
ssm_region        = "sa-east-1"

# Plan roles trust repository branches (read-only); apply roles trust only the matching GitHub Environment, restricted to main.
github_repository           = "vcarc/BMH-Forms-App"
create_github_oidc_provider = false

# Environments allowed to provision infrastructure. Policy, bucket, topic and alarm names are derived as bmh-<env>-<purpose>;
# the static IP name, DNS record and synthetic_data are read from infra/environments/<env>/terraform.tfvars.json (prod has no file yet, so none).
# Editing them there changes that environment's IAM once this bootstrap is applied.
environments = ["staging", "prod"]

# Existing IAM user allowed to assume the operator roles with MFA, and the environments that get one (never prod).
operator_user_arn     = "arn:aws:iam::128902946203:user/Vitoria"
operator_environments = ["staging"]
