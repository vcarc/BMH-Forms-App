resource "aws_lightsail_instance" "app" {
  name              = var.instance_name
  availability_zone = var.availability_zone
  blueprint_id      = var.blueprint_id
  bundle_id         = var.bundle_id
  key_pair_name     = var.ssh_key_pair_name
  ip_address_type   = "ipv4"
}
locals {
  # The address the server answers on: the reserved static IP when one is named, else the instance's own.
  public_address = var.static_ip_name != null ? aws_lightsail_static_ip_attachment.app[0].ip_address : aws_lightsail_instance.app.public_ip_address
}

# The static IP is reserved in the operator-owned bootstrap. Leave static_ip_name null until the address should move to this server.

resource "aws_lightsail_static_ip_attachment" "app" {
  count          = var.static_ip_name != null ? 1 : 0
  static_ip_name = var.static_ip_name
  instance_name  = aws_lightsail_instance.app.name
}
# This is the COMPLETE firewall, not an additive rule set.
resource "aws_lightsail_instance_public_ports" "app" {
  instance_name = aws_lightsail_instance.app.name
  port_info {
    protocol          = "tcp"
    from_port         = 22
    to_port           = 22
    cidrs             = var.ssh_cidrs
    cidr_list_aliases = var.enable_lightsail_connect ? ["lightsail-connect"] : []
  }
  # HTTP must remain reachable for redirects and ACME HTTP-01 challenges.
  port_info {
    protocol  = "tcp"
    from_port = 80
    to_port   = 80
    cidrs     = ["0.0.0.0/0"]
  }
  port_info {
    protocol  = "tcp"
    from_port = 443
    to_port   = 443
    cidrs     = var.https_cidrs
  }
}

# The zone and its other records remain outside this environment's ownership.
resource "aws_route53_record" "app" {
  count           = var.dns_record == null ? 0 : 1
  zone_id         = var.dns_record.zone_id
  name            = var.dns_record.name
  type            = "A"
  ttl             = 300
  records         = [local.public_address]
  allow_overwrite = false
  lifecycle {
    precondition {
      condition     = try(var.app_parameters["domain"], "") == var.dns_record.name
      error_message = "The managed DNS record must match the application's domain parameter."
    }
  }
}
