# Keep the existing production address stable when introducing counted resources.
moved {
  from = aws_lightsail_instance.app
  to   = aws_lightsail_instance.app[0]
}

resource "aws_lightsail_instance" "app" {
  count             = var.environment == "prod" ? 1 : 0
  name              = var.instance_name
  availability_zone = var.availability_zone
  blueprint_id      = var.blueprint_id
  bundle_id         = var.bundle_id
  key_pair_name     = var.ssh_key_pair_name
  ip_address_type   = var.ip_address_type

  # Require a reviewed migration before replacing a server.
  lifecycle { prevent_destroy = true }
}
# Staging contains synthetic data and can be recreated without a static IP.
resource "aws_lightsail_instance" "staging" {
  count             = var.environment == "staging" && var.instance_enabled ? 1 : 0
  name              = var.instance_name
  availability_zone = var.availability_zone
  blueprint_id      = var.blueprint_id
  bundle_id         = var.bundle_id
  key_pair_name     = var.ssh_key_pair_name
  ip_address_type   = var.ip_address_type
  tags = {
    Project     = "BMH"
    Environment = "staging"
    ExpiresAt   = var.staging_expires_at
  }
  lifecycle {
    precondition {
      condition     = var.staging_expires_at != null
      error_message = "Active staging requires an explicit UTC expiry."
    }
  }
}
locals {
  instance = try(aws_lightsail_instance.app[0], aws_lightsail_instance.staging[0], null)
}

# Only production reserves a static IP in the operator-owned bootstrap.

moved {
  from = aws_lightsail_static_ip_attachment.app
  to   = aws_lightsail_static_ip_attachment.app[0]
}
resource "aws_lightsail_static_ip_attachment" "app" {
  count          = var.environment == "prod" ? 1 : 0
  static_ip_name = var.static_ip_name
  instance_name  = local.instance.name
}
# This is the COMPLETE firewall, not an additive rule set.
moved {
  from = aws_lightsail_instance_public_ports.app
  to   = aws_lightsail_instance_public_ports.app[0]
}
resource "aws_lightsail_instance_public_ports" "app" {
  count         = var.instance_enabled ? 1 : 0
  instance_name = local.instance.name
  port_info {
    protocol          = "tcp"
    from_port         = 22
    to_port           = 22
    cidrs             = var.ssh_cidrs
    ipv6_cidrs        = var.ip_address_type == "dualstack" ? var.ssh_ipv6_cidrs : []
    cidr_list_aliases = var.environment == "staging" ? ["lightsail-connect"] : []
  }
  # HTTP must remain reachable for redirects and ACME HTTP-01 challenges.
  port_info {
    protocol   = "tcp"
    from_port  = 80
    to_port    = 80
    cidrs      = ["0.0.0.0/0"]
    ipv6_cidrs = var.ip_address_type == "dualstack" ? ["::/0"] : []
  }
  port_info {
    protocol   = "tcp"
    from_port  = 443
    to_port    = 443
    cidrs      = var.https_cidrs
    ipv6_cidrs = var.ip_address_type == "dualstack" ? var.https_ipv6_cidrs : []
  }
}

# The zone and its other records remain outside this environment's ownership.
resource "aws_route53_record" "app" {
  count           = var.dns_record == null || !var.instance_enabled ? 0 : 1
  zone_id         = var.dns_record.zone_id
  name            = var.dns_record.name
  type            = "A"
  ttl             = 300
  records         = [var.environment == "prod" ? aws_lightsail_static_ip_attachment.app[0].ip_address : local.instance.public_ip_address]
  allow_overwrite = false
  lifecycle {
    precondition {
      condition     = try(var.app_parameters["domain"], "") == var.dns_record.name
      error_message = "The managed DNS record must match the application's domain parameter."
    }
  }
}
