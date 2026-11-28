# Bootstrap inputs: the account's trust boundary (state bucket, GitHub OIDC roles, service identities, operator role).
# Reviewed, nonsecret configuration. The operator applies it from a workstation; the pipeline never does.

aws_account_id    = "128902946203"
state_bucket_name = "bmh-terraform-state-128902946203-us-east-1"
aws_region        = "us-east-1"
ssm_region        = "sa-east-1"

# Plan roles trust repository branches (read-only); apply roles trust only the matching GitHub Environment, restricted to main.
github_repository           = "vcarc/BMH-Forms-App"
create_github_oidc_provider = false

# Environments allowed to provision infrastructure. Policy, bucket, topic and alarm names are derived as bmh-<env>-<purpose>.
# Staging owns its DNS record (write the same record in infra/environments/staging/main.tf). Prod owns neither a DNS record nor a static IP yet:
# the live server keeps both until the address is moved by hand; add them here then.
environments = {
  staging = {
    dns_record = { zone_id = "Z040567839JI8VB7FWVGY", name = "staging-forms.casadosinsights.com.br" }
  }
  prod = {}
}

# Existing IAM user allowed to assume the operator roles with MFA, and the environments that get one (never prod).
operator_user_arn     = "arn:aws:iam::128902946203:user/Vitoria"
operator_environments = ["staging"]
