locals {
  environments_directory = coalesce(var.environments_directory, "${path.module}/../environments")
  # The one source of each environment's values is its own terraform.tfvars.json; an environment without the file or a key gets the default.
  environment_values = { for environment in var.environments : environment => jsondecode(
    fileexists("${local.environments_directory}/${environment}/terraform.tfvars.json") ? file("${local.environments_directory}/${environment}/terraform.tfvars.json") : "{}"
  ) }
  provisioning = { for environment, values in local.environment_values : environment => {
    static_ip_name = try(values.static_ip_name, null)
    dns_record     = try(values.dns_record, null)
    # True when the environment holds only synthetic data: its apply role may delete the instance (lightsail:DeleteInstance), its plan and apply roles may read /bmh/<env>/allowed-cidrs and the failure diagnostics may print its logs.
    synthetic_data = try(values.synthetic_data, false)
  } }
}
locals {
  # Two naming patterns, both derived here and in the environment module, never passed in:
  #   bmh-<env>-<purpose>  everything the environment owns: policies, bucket, topic, alarms, pipeline roles, instance.
  #   bmh-<purpose>-<env>  IAM users (bmh-server-<env>, bmh-email-<env>, bmh-restore-<env>) and the operator role.
  names = { for environment in keys(local.provisioning) : environment => {
    restore_policy = "bmh-${environment}-restore-policy"
    server_policy  = "bmh-${environment}-server-policy"
    email_policy   = "bmh-${environment}-email-policy"
    bucket         = "bmh-${environment}-backups-${var.aws_account_id}-${var.aws_region}"
    sns_topic      = "bmh-${environment}-backup-alerts"
    alarm_prefix   = "bmh-${environment}-backup"
    nginx_alarm    = "bmh-${environment}-nginx-5xx"
  } }
  # Key: <environment>-<kind>; the user is named bmh-<kind>-<environment>.
  service_users = merge(
    { for environment in keys(local.provisioning) : "${environment}-restore" => { environment = environment, kind = "restore" } },
    { for environment in keys(local.provisioning) : "${environment}-server" => { environment = environment, kind = "server" } },
    { for environment in keys(local.provisioning) : "${environment}-email" => { environment = environment, kind = "email" } },
  )
  state_keys = { for environment in keys(local.provisioning) : environment => "bmh/${environment}/terraform.tfstate" }
}
# Static-IP ARNs contain generated IDs and this provider cannot tag them.
# Owning them in bootstrap avoids granting roles a regional StaticIp/* wildcard.
locals {
  static_ips = { for environment, config in local.provisioning : environment => config.static_ip_name if config.static_ip_name != null }
}
# A configured static IP already exists: import it, never allocate a replacement.
import {
  for_each = local.static_ips
  to       = aws_lightsail_static_ip.environment[each.key]
  id       = each.value
}
resource "aws_lightsail_static_ip" "environment" {
  for_each = local.static_ips
  name     = each.value
  lifecycle { prevent_destroy = true }
}
resource "aws_iam_policy" "infrastructure" {
  for_each    = local.provisioning
  name        = "bmh-${each.key}-infrastructure"
  description = "Provision BMH ${each.key} resources and its Terraform state."
  policy = jsonencode({ Version = "2012-10-17", Statement = concat([
    {
      Sid      = "WriteEnvironmentState"
      Effect   = "Allow"
      Action   = ["s3:GetObject", "s3:PutObject"]
      Resource = "${aws_s3_bucket.state.arn}/${local.state_keys[each.key]}"
    },
    {
      Sid      = "ManageEnvironmentStateLock"
      Effect   = "Allow"
      Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
      Resource = "${aws_s3_bucket.state.arn}/${local.state_keys[each.key]}.tflock"
    },
    {
      Sid       = "ListEnvironmentState"
      Effect    = "Allow"
      Action    = "s3:ListBucket"
      Resource  = aws_s3_bucket.state.arn
      Condition = { StringEquals = { "s3:prefix" = [local.state_keys[each.key], "${local.state_keys[each.key]}.tflock"] } }
    },
    {
      Sid       = "InspectLightsail"
      Effect    = "Allow"
      Action    = ["lightsail:GetInstance", "lightsail:GetInstancePortStates", "lightsail:GetStaticIp", "lightsail:GetOperation", "lightsail:GetOperations", "lightsail:GetKeyPair"]
      Resource  = "*"
      Condition = { StringEquals = { "aws:RequestedRegion" = var.aws_region } }
    },
    {
      Sid      = "CreateEnvironmentInstance"
      Effect   = "Allow"
      Action   = ["lightsail:CreateInstances"]
      Resource = "*"
      Condition = { StringEquals = {
        "aws:RequestedRegion"        = var.aws_region
        "aws:RequestTag/Project"     = "BMH"
        "aws:RequestTag/Environment" = each.key
      } }
    },
    {
      Sid       = "ConfigureEnvironmentInstance"
      Effect    = "Allow"
      Action    = concat(["lightsail:PutInstancePublicPorts", "lightsail:CloseInstancePublicPorts", "lightsail:SetIpAddressType"], each.value.synthetic_data ? ["lightsail:DeleteInstance"] : [], contains(keys(local.static_ips), each.key) ? ["lightsail:AttachStaticIp"] : [])
      Resource  = "arn:aws:lightsail:${var.aws_region}:${var.aws_account_id}:Instance/*"
      Condition = { StringEquals = { "aws:ResourceTag/Project" = "BMH", "aws:ResourceTag/Environment" = each.key } }
    },
    {
      Sid      = "TagEnvironmentInstance"
      Effect   = "Allow"
      Action   = ["lightsail:TagResource"]
      Resource = "arn:aws:lightsail:${var.aws_region}:${var.aws_account_id}:Instance/*"
      Condition = {
        StringEquals         = { "aws:ResourceTag/Project" = "BMH", "aws:ResourceTag/Environment" = each.key }
        StringEqualsIfExists = { "aws:RequestTag/Project" = "BMH", "aws:RequestTag/Environment" = each.key }
      }
    },
    {
      Sid       = "ReadLogGroupMetadata"
      Effect    = "Allow"
      Action    = ["logs:DescribeLogGroups"]
      Resource  = "*"
      Condition = { StringEquals = { "aws:RequestedRegion" = var.aws_region } }
    },
    {
      Sid      = "ManageEnvironmentLogGroups"
      Effect   = "Allow"
      Action   = ["logs:CreateLogGroup", "logs:DeleteLogGroup", "logs:PutRetentionPolicy", "logs:DeleteRetentionPolicy", "logs:ListTagsForResource", "logs:TagResource", "logs:UntagResource", "logs:DescribeMetricFilters", "logs:PutMetricFilter", "logs:DeleteMetricFilter"]
      Resource = flatten([for service in ["app", "nginx", "backup"] : ["arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:/bmh/${each.key}/${service}", "arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:/bmh/${each.key}/${service}:*"]])
    },
    {
      Sid      = "ManageEnvironmentAlarms"
      Effect   = "Allow"
      Action   = ["cloudwatch:DescribeAlarms", "cloudwatch:PutMetricAlarm", "cloudwatch:DeleteAlarms", "cloudwatch:ListTagsForResource", "cloudwatch:TagResource", "cloudwatch:UntagResource"]
      Resource = ["arn:aws:cloudwatch:${var.aws_region}:${var.aws_account_id}:alarm:${local.names[each.key].alarm_prefix}-health", "arn:aws:cloudwatch:${var.aws_region}:${var.aws_account_id}:alarm:${local.names[each.key].nginx_alarm}"]
    },
    {
      Sid      = "ManageAlertTopic"
      Effect   = "Allow"
      Action   = ["sns:CreateTopic", "sns:DeleteTopic", "sns:GetTopicAttributes", "sns:SetTopicAttributes", "sns:ListTagsForResource", "sns:TagResource", "sns:UntagResource", "sns:GetSubscriptionAttributes", "sns:SetSubscriptionAttributes", "sns:Unsubscribe"]
      Resource = "arn:aws:sns:${var.aws_region}:${var.aws_account_id}:${local.names[each.key].sns_topic}"
    },
    {
      Sid       = "SubscribeAlertEmail"
      Effect    = "Allow"
      Action    = "sns:Subscribe"
      Resource  = "arn:aws:sns:${var.aws_region}:${var.aws_account_id}:${local.names[each.key].sns_topic}"
      Condition = { StringEquals = { "sns:Protocol" = "email" } }
    },
    {
      Sid    = "ManageEnvironmentMetadata"
      Effect = "Allow"
      Action = ["ssm:GetParameter", "ssm:GetParameters", "ssm:PutParameter", "ssm:ListTagsForResource", "ssm:AddTagsToResource", "ssm:RemoveTagsFromResource"]
      Resource = concat(
        [for name in ["db-user", "domain"] : "arn:aws:ssm:${var.ssm_region}:${var.aws_account_id}:parameter/bmh/${each.key}/${name}"],
        [for name in ["bucket", "region"] : "arn:aws:ssm:${var.ssm_region}:${var.aws_account_id}:parameter/bmh/backup/${each.key}/${name}"]
      )
      }, {
      Sid       = "InspectEnvironmentParameterMetadata"
      Effect    = "Allow"
      Action    = ["ssm:DescribeParameters"]
      Resource  = "*"
      Condition = { StringEquals = { "aws:RequestedRegion" = var.ssm_region } }
    }
    ], contains(keys(local.static_ips), each.key) ? [{
      Sid      = "AttachEnvironmentAddress"
      Effect   = "Allow"
      Action   = ["lightsail:AttachStaticIp", "lightsail:DetachStaticIp"]
      Resource = aws_lightsail_static_ip.environment[each.key].arn
    }] : [], [
    {
      # Settings a person owns: the pipeline reads them and can never write them. Only an environment with synthetic data keeps an allow-list of addresses.
      Sid    = "ReadPersonOwnedParameters"
      Effect = "Allow"
      Action = ["ssm:GetParameter"]
      Resource = concat(
        ["arn:aws:ssm:${var.ssm_region}:${var.aws_account_id}:parameter/bmh/backup/${each.key}/alert-recipient"],
        each.value.synthetic_data ? ["arn:aws:ssm:${var.ssm_region}:${var.aws_account_id}:parameter/bmh/${each.key}/allowed-cidrs"] : []
      )
    },
    {
      Sid      = "ManageBackupBucket"
      Effect   = "Allow"
      Action   = ["s3:CreateBucket", "s3:ListBucket", "s3:GetBucketLocation", "s3:GetBucketAcl", "s3:GetBucketCORS", "s3:GetBucketWebsite", "s3:GetBucketVersioning", "s3:GetAccelerateConfiguration", "s3:GetBucketRequestPayment", "s3:GetBucketLogging", "s3:GetLifecycleConfiguration", "s3:GetReplicationConfiguration", "s3:GetBucketObjectLockConfiguration", "s3:GetEncryptionConfiguration", "s3:GetBucketPolicy", "s3:GetBucketTagging", "s3:GetBucketPublicAccessBlock", "s3:GetBucketOwnershipControls", "s3:PutBucketTagging", "s3:PutBucketPublicAccessBlock", "s3:PutBucketOwnershipControls", "s3:PutBucketVersioning", "s3:PutEncryptionConfiguration", "s3:PutBucketPolicy", "s3:PutLifecycleConfiguration", "s3:DeleteBucketPolicy"]
      Resource = "arn:aws:s3:::${local.names[each.key].bucket}"
    }
  ]) })
}
resource "aws_iam_role_policy_attachment" "infrastructure" {
  for_each   = local.provisioning
  role       = aws_iam_role.infra_apply[each.key].name
  policy_arn = aws_iam_policy.infrastructure[each.key].arn
}
resource "aws_iam_role_policy" "dns" {
  for_each = { for environment, config in local.provisioning : environment => config.dns_record if config.dns_record != null }
  name     = "bmh-dns-record"
  role     = aws_iam_role.infra_apply[each.key].id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    {
      Sid      = "ReadApplicationZone"
      Effect   = "Allow"
      Action   = ["route53:GetHostedZone", "route53:ListResourceRecordSets", "route53:ListTagsForResource"]
      Resource = "arn:aws:route53:::hostedzone/${each.value.zone_id}"
    },
    {
      Sid      = "ManageApplicationAddress"
      Effect   = "Allow"
      Action   = "route53:ChangeResourceRecordSets"
      Resource = "arn:aws:route53:::hostedzone/${each.value.zone_id}"
      Condition = { "ForAllValues:StringEquals" = {
        "route53:ChangeResourceRecordSetsNormalizedRecordNames" = [each.value.name]
        "route53:ChangeResourceRecordSetsRecordTypes"           = ["A"]
        "route53:ChangeResourceRecordSetsActions"               = ["CREATE", "UPSERT", "DELETE"]
      } }
    },
    {
      Sid      = "WaitForDnsPropagation"
      Effect   = "Allow"
      Action   = "route53:GetChange"
      Resource = "arn:aws:route53:::change/*"
    }
  ] })
}
