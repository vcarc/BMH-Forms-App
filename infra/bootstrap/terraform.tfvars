# Bootstrap inputs: the account's trust boundary (state bucket, GitHub OIDC roles, service identities, operator role).
# Reviewed, nonsecret configuration. The operator applies it from a workstation; the pipeline never does.

aws_account_id    = "128902946203"
state_bucket_name = "bmh-terraform-state-128902946203-us-east-1"
aws_region        = "us-east-1"
ssm_region        = "sa-east-1"

# Plan roles trust repository branches (read-only); apply roles trust only the matching GitHub Environment, restricted to main.
github_repository           = "vcarc/BMH-Forms-App"
create_github_oidc_provider = false

# Policy, bucket, topic and alarm names are derived as bmh-<env>-<purpose>; only the static IP and the DNS record are named here.
# A static IP named here is imported, never allocated. An environment without one is listed with no static_ip_name.
provisioning = {
  staging = {
    dns_record     = { zone_id = "Z040567839JI8VB7FWVGY", name = "staging-forms.casadosinsights.com.br" }
    synthetic_data = true
  }
  prod = {}
}

# Existing IAM user allowed to assume the operator roles with MFA, and the environments that get one (never prod).
operator_user_arn     = "arn:aws:iam::128902946203:user/Vitoria"
operator_environments = ["staging"]
