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
# Reuse reviewed staging scopes. These policies cannot edit themselves, the
# GitHub role, the operator role, or runtime permissions boundaries.
resource "aws_iam_role_policy_attachment" "operator_infrastructure" {
  count      = var.operator_user_arn == null ? 0 : 1
  role       = aws_iam_role.operator[0].name
  policy_arn = aws_iam_policy.infrastructure["staging"].arn
}
resource "aws_iam_role_policy_attachment" "operator_identities" {
  count      = var.operator_user_arn == null ? 0 : 1
  role       = aws_iam_role.operator[0].name
  policy_arn = aws_iam_policy.identities["staging"].arn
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
      "arn:aws:iam::${var.aws_account_id}:role/gha-staging-plan",
      "arn:aws:iam::${var.aws_account_id}:role/gha-staging-apply",
      "arn:aws:iam::${var.aws_account_id}:policy/bmh-github-staging-infrastructure",
      "arn:aws:iam::${var.aws_account_id}:policy/bmh-github-staging-identities"
      ], [for kind in ["app", "backup", "restore"] :
      "arn:aws:iam::${var.aws_account_id}:policy/bmh-staging-${kind}-boundary"
    ])
  }] })
}
