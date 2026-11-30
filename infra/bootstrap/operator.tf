# Named like the IAM users, bmh-<purpose>-<env>, because it is a person's identity (see provisioning.tf).
locals {
  operator_environments = var.operator_user_arn == null ? toset([]) : toset(var.operator_environments)
  # DNS grants exist only for environments that own a DNS record.
  operator_dns_environments = toset([for environment in local.operator_environments : environment if var.environments[environment].dns_record != null])
}
moved {
  from = aws_iam_role.operator[0]
  to   = aws_iam_role.operator["staging"]
}
moved {
  from = aws_iam_role_policy_attachment.operator_infrastructure[0]
  to   = aws_iam_role_policy_attachment.operator_infrastructure["staging"]
}
moved {
  from = aws_iam_role_policy.operator_dns[0]
  to   = aws_iam_role_policy.operator_dns["staging"]
}
moved {
  from = aws_iam_role_policy.operator_security[0]
  to   = aws_iam_role_policy.operator_security["staging"]
}
resource "aws_iam_role" "operator" {
  for_each             = local.operator_environments
  name                 = "bmh-infra-${each.key}"
  description          = "Human Terraform access to BMH ${each.key} infrastructure."
  max_session_duration = 3600
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect    = "Allow"
    Principal = { AWS = var.operator_user_arn }
    Action    = "sts:AssumeRole"
    Condition = { Bool = { "aws:MultiFactorAuthPresent" = "true" } }
  }] })
  lifecycle { prevent_destroy = true }
}
# Reuse the reviewed environment scope. These permissions cannot edit themselves, the
# pipeline roles, the operator roles, or the service users' policies.
resource "aws_iam_role_policy_attachment" "operator_infrastructure" {
  for_each   = local.operator_environments
  role       = aws_iam_role.operator[each.key].name
  policy_arn = aws_iam_policy.infrastructure[each.key].arn
}
resource "aws_iam_role_policy" "operator_dns" {
  for_each = local.operator_dns_environments
  name     = "bmh-${each.key}-dns"
  role     = aws_iam_role.operator[each.key].id
  policy   = aws_iam_role_policy.dns[each.key].policy
}
# Every environment's pipeline roles and policies are protected, not only the operator's own.
resource "aws_iam_role_policy" "operator_security" {
  for_each = local.operator_environments
  name     = "bmh-protect-security-configuration"
  role     = aws_iam_role.operator[each.key].id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Sid    = "ProtectSecurityConfiguration"
    Effect = "Deny"
    Action = "iam:*"
    Resource = concat(
      [for environment in local.operator_environments : "arn:aws:iam::${var.aws_account_id}:role/bmh-infra-${environment}"],
      flatten([for environment in keys(var.environments) : concat(
        [for role in ["plan", "apply", "deploy"] : "arn:aws:iam::${var.aws_account_id}:role/bmh-${environment}-${role}"],
        [for policy in [aws_iam_policy.infrastructure[environment].name, local.names[environment].restore_policy, local.names[environment].server_policy, local.names[environment].logs_policy, local.names[environment].email_policy] : "arn:aws:iam::${var.aws_account_id}:policy/${policy}"]
      )])
    )
  }] })
}
