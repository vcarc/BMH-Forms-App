# Named like the IAM users, bmh-<purpose>-<env>, because it is a person's identity (see provisioning.tf).
resource "aws_iam_role" "operator" {
  count                = var.operator_user_arn == null ? 0 : 1
  name                 = "bmh-infra-staging"
  description          = "Human Terraform access to BMH staging infrastructure."
  max_session_duration = 3600
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect    = "Allow"
    Principal = { AWS = var.operator_user_arn }
    Action    = "sts:AssumeRole"
    Condition = { Bool = { "aws:MultiFactorAuthPresent" = "true" } }
  }] })
  lifecycle { prevent_destroy = true }
}
# Reuse the reviewed staging scope. These permissions cannot edit themselves, the
# pipeline roles, the operator role, or the service users' policies.
resource "aws_iam_role_policy_attachment" "operator_infrastructure" {
  count      = var.operator_user_arn == null ? 0 : 1
  role       = aws_iam_role.operator[0].name
  policy_arn = aws_iam_policy.infrastructure["staging"].arn
}
resource "aws_iam_role_policy" "operator_dns" {
  count  = var.operator_user_arn == null ? 0 : try(var.provisioning["staging"].dns_record, null) == null ? 0 : 1
  name   = "bmh-staging-dns"
  role   = aws_iam_role.operator[0].id
  policy = aws_iam_role_policy.dns["staging"].policy
}
resource "aws_iam_role_policy" "operator_security" {
  count = var.operator_user_arn == null ? 0 : 1
  name  = "bmh-protect-security-configuration"
  role  = aws_iam_role.operator[0].id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Sid    = "ProtectSecurityConfiguration"
    Effect = "Deny"
    Action = "iam:*"
    Resource = concat([
      "arn:aws:iam::${var.aws_account_id}:role/bmh-infra-staging",
      "arn:aws:iam::${var.aws_account_id}:role/bmh-staging-plan",
      "arn:aws:iam::${var.aws_account_id}:role/bmh-staging-apply",
      "arn:aws:iam::${var.aws_account_id}:role/bmh-staging-deploy",
      "arn:aws:iam::${var.aws_account_id}:policy/bmh-staging-infrastructure"
      ], [for policy in [local.names["staging"].app_policy, local.names["staging"].backup_policy, local.names["staging"].restore_policy, local.names["staging"].server_policy, local.names["staging"].email_policy] :
      "arn:aws:iam::${var.aws_account_id}:policy/${policy}"
    ])
  }] })
}
