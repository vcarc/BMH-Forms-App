output "state_bucket_name" {
  description = "Name of the shared private bucket that holds Terraform state."
  value       = aws_s3_bucket.state.bucket
}
output "infrastructure_role_arns" {
  description = "Use plan roles for Terraform planning and apply roles only from protected GitHub Environments."
  value = {
    plan   = { for name, role in aws_iam_role.infra_plan : name => role.arn }
    apply  = { for name, role in aws_iam_role.infra_apply : name => role.arn }
    deploy = { for name, role in aws_iam_role.deploy : name => role.arn }
  }
}
output "environment_bootstrap" {
  description = "Pass these nonsecret values to the corresponding environment root."
  value = { for environment, config in var.environments : environment => {
    static_ip_name = try(aws_lightsail_static_ip.environment[environment].name, null)
    static_ip      = try(aws_lightsail_static_ip.environment[environment].ip_address, null)
  } }
}
