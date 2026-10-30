# Bootstrap is operator-owned. Environment roles cannot edit these permissions.
variable "provisioning" {
  description = "Exact resource names for environments allowed to provision infrastructure."
  type = map(object({
    dns_record          = optional(object({ zone_id = string, name = string }))
    static_ip_name      = optional(string)
    host_policy_name    = string
    backup_policy_name  = string
    restore_policy_name = string
    backup_bucket_name  = optional(string)
    sns_topic_name      = string
    alarm_name_prefix   = string
  }))
  default = {}
  validation {
    condition = alltrue([for environment in keys(var.provisioning) :
      contains(var.github_environments, environment)
    ]) && (length(var.provisioning) == 0 || var.github_repository != null)
    error_message = "Provisioning requires a configured repository and a matching GitHub environment role."
  }
  validation {
    condition = alltrue(flatten([for config in values(var.provisioning) : [
      for name in [config.host_policy_name, config.backup_policy_name, config.restore_policy_name] : can(regex("^BMH-[A-Za-z0-9_-]+$", name))
    ]]))
    error_message = "Runtime policy names must start with BMH- and cannot overlap bootstrap policy names."
  }
  validation {
    condition = length(distinct(flatten([for config in values(var.provisioning) :
      [config.host_policy_name, config.backup_policy_name, config.restore_policy_name]
    ]))) == length(var.provisioning) * 3
    error_message = "Every runtime managed policy must belong to exactly one environment and user."
  }
  validation {
    condition = alltrue([for config in values(var.provisioning) :
      (config.static_ip_name == null || can(regex("^[A-Za-z0-9_-]+$", config.static_ip_name))) &&
      can(regex("^[A-Za-z0-9_-]+$", config.sns_topic_name)) &&
      can(regex("^[A-Za-z0-9_-]+$", config.alarm_name_prefix)) &&
      (config.backup_bucket_name == null || can(regex("^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$", config.backup_bucket_name)))
    ])
    error_message = "Use literal AWS resource names without wildcards."
  }
  validation {
    condition = alltrue([
      length(distinct(compact([for config in values(var.provisioning) : config.static_ip_name]))) == length(compact([for config in values(var.provisioning) : config.static_ip_name])),
      length(distinct([for config in values(var.provisioning) : config.sns_topic_name])) == length(var.provisioning),
      length(distinct([for config in values(var.provisioning) : config.alarm_name_prefix])) == length(var.provisioning),
      length(distinct(compact([for config in values(var.provisioning) : config.backup_bucket_name]))) == length(compact([for config in values(var.provisioning) : config.backup_bucket_name]))
    ])
    error_message = "Staging and production must not share static IPs, buckets, alert topics or alarm names."
  }

  validation {
    condition     = alltrue([for environment, config in var.provisioning : environment != "prod" || config.static_ip_name != null])
    error_message = "Production requires its existing static IP name; staging does not reserve an address."
  }
  validation {
    condition = alltrue([for config in values(var.provisioning) : config.dns_record == null ? true : (
      can(regex("^Z[A-Z0-9]+$", config.dns_record.zone_id)) &&
      can(regex("^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$", config.dns_record.name))
    )])
    error_message = "DNS grants require an exact zone ID and a normalized DNS name."
  }
  validation {
    condition = length(distinct([for config in values(var.provisioning) :
      "${config.dns_record.zone_id}/${config.dns_record.name}" if config.dns_record != null
    ])) == length([for config in values(var.provisioning) : config.dns_record if config.dns_record != null])
    error_message = "Each environment must own a different DNS record."
  }

}
locals {
  provisioning_users = merge({}, [for environment, config in var.provisioning : {
    for kind, policy in { app = config.host_policy_name, backup = config.backup_policy_name, restore = config.restore_policy_name } :
    "${environment}-${kind}" => {
      environment = environment
      kind        = kind
      policy      = policy
      bucket      = config.backup_bucket_name
      user_arn    = "arn:aws:iam::${var.aws_account_id}:user/bmh-${kind}-${environment}"
    } if kind == "app" || config.backup_bucket_name != null
  }]...)
  state_keys = { for environment in keys(var.provisioning) : environment => "bmh/${environment == "prod" ? "production" : "staging"}/terraform.tfstate" }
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
  name        = "bmh-github-${each.key}-infrastructure"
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
      Resource = [for alarm in ["health", "heartbeat"] : "arn:aws:cloudwatch:${var.aws_region}:${var.aws_account_id}:alarm:${each.value.alarm_name_prefix}-${alarm}"]
    },
    {
      Sid      = "ManageAlertTopic"
      Effect   = "Allow"
      Action   = ["sns:CreateTopic", "sns:DeleteTopic", "sns:GetTopicAttributes", "sns:SetTopicAttributes", "sns:ListTagsForResource", "sns:TagResource", "sns:UntagResource", "sns:GetSubscriptionAttributes", "sns:SetSubscriptionAttributes", "sns:Unsubscribe"]
      Resource = "arn:aws:sns:${var.aws_region}:${var.aws_account_id}:${each.value.sns_topic_name}"
    },
    {
      Sid       = "SubscribeAlertEmail"
      Effect    = "Allow"
      Action    = "sns:Subscribe"
      Resource  = "arn:aws:sns:${var.aws_region}:${var.aws_account_id}:${each.value.sns_topic_name}"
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
        Resource = "arn:aws:s3:::${coalesce(each.value.backup_bucket_name, "unused")}"
      }
  ] : statement if each.value.backup_bucket_name != null]) })
}
resource "aws_iam_role_policy_attachment" "infrastructure" {
  for_each   = var.provisioning
  role       = aws_iam_role.infra_apply[each.key].name
  policy_arn = aws_iam_policy.infrastructure[each.key].arn
}

resource "aws_iam_policy" "identities" {
  depends_on  = [aws_iam_user.runtime]
  for_each    = var.provisioning
  name        = "bmh-github-${each.key}-identities"
  description = "Manage only bounded BMH ${each.key} runtime identities."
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
resource "aws_iam_role_policy_attachment" "identities" {
  for_each   = var.provisioning
  role       = aws_iam_role.infra_apply[each.key].name
  policy_arn = aws_iam_policy.identities[each.key].arn
}
output "environment_bootstrap" {
  description = "Pass these nonsecret values to the corresponding environment root."
  value = { for environment, config in var.provisioning : environment => {
    static_ip_name = try(aws_lightsail_static_ip.environment[environment].name, null)
    static_ip      = try(aws_lightsail_static_ip.environment[environment].ip_address, null)
    permissions_boundaries = { for key, user in local.provisioning_users :
      (user.kind == "app" ? "host" : user.kind) => aws_iam_policy.runtime_boundary[key].arn if user.environment == environment
    }
  } }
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
