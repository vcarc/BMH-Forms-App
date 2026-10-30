locals {
  # Every environment resource is named bmh-<env>-<purpose>. The environment module derives the same names.
  names = { for environment in keys(var.provisioning) : environment => {
    app_policy     = "bmh-${environment}-app-policy"
    backup_policy  = "bmh-${environment}-backup-policy"
    restore_policy = "bmh-${environment}-restore-policy"
    bucket         = "bmh-${environment}-backups-${var.aws_account_id}-${var.aws_region}"
    sns_topic      = "bmh-${environment}-backup-alerts"
    alarm_prefix   = "bmh-${environment}-backup"
  } }
  provisioning_users = merge({}, [for environment, config in var.provisioning : {
    for kind, policy in { app = local.names[environment].app_policy, backup = local.names[environment].backup_policy, restore = local.names[environment].restore_policy } :
    "${environment}-${kind}" => {
      environment = environment
      kind        = kind
      policy      = policy
      bucket      = config.backups ? local.names[environment].bucket : null
      user_arn    = "arn:aws:iam::${var.aws_account_id}:user/bmh-${kind}-${environment}"
    } if kind == "app" || config.backups
  }]...)
  state_keys = { for environment in keys(var.provisioning) : environment => "bmh/${environment}/terraform.tfstate" }
}
# Static-IP ARNs contain generated IDs and this provider cannot tag them.
# Owning them in bootstrap avoids granting roles a regional StaticIp/* wildcard.
resource "aws_lightsail_static_ip" "environment" {
  for_each = { for environment, config in var.provisioning : environment => config if environment == "prod" }
  name     = each.value.static_ip_name
  lifecycle { prevent_destroy = true }
}
resource "aws_iam_policy" "infrastructure" {
  for_each    = var.provisioning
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
      Action    = concat(["lightsail:PutInstancePublicPorts", "lightsail:SetIpAddressType"], each.key == "staging" ? ["lightsail:DeleteInstance"] : ["lightsail:AttachStaticIp"])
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
      Action   = ["logs:CreateLogGroup", "logs:DeleteLogGroup", "logs:PutRetentionPolicy", "logs:DeleteRetentionPolicy", "logs:ListTagsForResource", "logs:TagResource", "logs:UntagResource"]
      Resource = flatten([for service in ["app", "nginx", "backup"] : ["arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:/bmh/${each.key}/${service}", "arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:/bmh/${each.key}/${service}:*"]])
    },
    {
      Sid      = "ManageBackupAlarms"
      Effect   = "Allow"
      Action   = ["cloudwatch:DescribeAlarms", "cloudwatch:PutMetricAlarm", "cloudwatch:DeleteAlarms", "cloudwatch:ListTagsForResource", "cloudwatch:TagResource", "cloudwatch:UntagResource"]
      Resource = [for alarm in ["health", "heartbeat"] : "arn:aws:cloudwatch:${var.aws_region}:${var.aws_account_id}:alarm:${local.names[each.key].alarm_prefix}-${alarm}"]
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
        [for name in ["db-user", "domain", "mail-server", "mail-sender", "recaptcha-site-key"] : "arn:aws:ssm:${var.ssm_region}:${var.aws_account_id}:parameter/bmh/${each.key}/${name}"],
        [for name in ["bucket", "region"] : "arn:aws:ssm:${var.ssm_region}:${var.aws_account_id}:parameter/bmh/backup/${each.key}/${name}"]
      )
      }, {
      Sid       = "InspectEnvironmentParameterMetadata"
      Effect    = "Allow"
      Action    = ["ssm:DescribeParameters"]
      Resource  = "*"
      Condition = { StringEquals = { "aws:RequestedRegion" = var.ssm_region } }
    }
    ], each.key == "prod" ? [{
      Sid      = "AttachEnvironmentAddress"
      Effect   = "Allow"
      Action   = ["lightsail:AttachStaticIp", "lightsail:DetachStaticIp"]
      Resource = aws_lightsail_static_ip.environment[each.key].arn
      }] : [], [for statement in [
      {
        Sid      = "ManageBackupBucket"
        Effect   = "Allow"
        Action   = ["s3:CreateBucket", "s3:ListBucket", "s3:GetBucketLocation", "s3:GetBucketAcl", "s3:GetBucketCORS", "s3:GetBucketWebsite", "s3:GetBucketVersioning", "s3:GetAccelerateConfiguration", "s3:GetBucketRequestPayment", "s3:GetBucketLogging", "s3:GetLifecycleConfiguration", "s3:GetReplicationConfiguration", "s3:GetBucketObjectLockConfiguration", "s3:GetEncryptionConfiguration", "s3:GetBucketPolicy", "s3:GetBucketTagging", "s3:GetBucketPublicAccessBlock", "s3:GetBucketOwnershipControls", "s3:PutBucketTagging", "s3:PutBucketPublicAccessBlock", "s3:PutBucketOwnershipControls", "s3:PutBucketVersioning", "s3:PutEncryptionConfiguration", "s3:PutBucketPolicy", "s3:PutLifecycleConfiguration", "s3:DeleteBucketPolicy"]
        Resource = "arn:aws:s3:::${local.names[each.key].bucket}"
      }
  ] : statement if each.value.backups]) })
}
resource "aws_iam_role_policy_attachment" "infrastructure" {
  for_each   = var.provisioning
  role       = aws_iam_role.infra_apply[each.key].name
  policy_arn = aws_iam_policy.infrastructure[each.key].arn
}
resource "aws_iam_policy" "runtime_users" {
  depends_on  = [aws_iam_user.runtime]
  for_each    = var.provisioning
  name        = "bmh-${each.key}-runtime-users"
  description = "Manage only the bounded BMH ${each.key} runtime users and their policies."
  policy = jsonencode({ Version = "2012-10-17", Statement = concat([
    {
      Sid      = "InspectEnvironmentUsers"
      Effect   = "Allow"
      Action   = ["iam:GetUser", "iam:ListUserTags", "iam:ListAttachedUserPolicies"]
      Resource = [for user in values(local.provisioning_users) : user.user_arn if user.environment == each.key]
    },
    {
      Sid      = "ManageRuntimePolicies"
      Effect   = "Allow"
      Action   = ["iam:CreatePolicy", "iam:GetPolicy", "iam:GetPolicyVersion", "iam:ListPolicyVersions", "iam:CreatePolicyVersion", "iam:SetDefaultPolicyVersion", "iam:DeletePolicyVersion", "iam:DeletePolicy", "iam:ListPolicyTags", "iam:TagPolicy", "iam:UntagPolicy"]
      Resource = [for user in values(local.provisioning_users) : "arn:aws:iam::${var.aws_account_id}:policy/${user.policy}" if user.environment == each.key]
    }
    ], flatten([for key, user in local.provisioning_users : [
      {
        Sid      = "Attach${title(user.kind)}Policy"
        Effect   = "Allow"
        Action   = ["iam:AttachUserPolicy", "iam:DetachUserPolicy"]
        Resource = user.user_arn
        Condition = { ArnEquals = {
          "iam:PolicyARN"           = "arn:aws:iam::${var.aws_account_id}:policy/${user.policy}"
          "iam:PermissionsBoundary" = aws_iam_policy.runtime_boundary[key].arn
        } }
      }
  ] if user.environment == each.key])) })
}
resource "aws_iam_role_policy_attachment" "runtime_users" {
  for_each   = var.provisioning
  role       = aws_iam_role.infra_apply[each.key].name
  policy_arn = aws_iam_policy.runtime_users[each.key].arn
}
resource "aws_iam_role_policy" "dns" {
  for_each = { for environment, config in var.provisioning : environment => config.dns_record if config.dns_record != null }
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
# Only the staging runner can persist its certificate state; hosts get no grant.
resource "aws_iam_role_policy" "staging_certificates" {
  for_each = { for environment, config in var.provisioning : environment => config if environment == "staging" && config.dns_record != null }
  name     = "bmh-staging-certificates"
  role     = aws_iam_role.infra_apply[each.key].id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect   = "Allow"
    Action   = ["s3:GetObject", "s3:PutObject"]
    Resource = "${aws_s3_bucket.state.arn}/bmh/staging/certificates/${each.value.dns_record.name}.tar.gz"
    }, {
    Effect   = "Allow"
    Action   = "s3:ListBucket"
    Resource = aws_s3_bucket.state.arn
    Condition = { StringEquals = {
      "s3:prefix" = "bmh/staging/certificates/${each.value.dns_record.name}.tar.gz"
    } }
  }] })
}
