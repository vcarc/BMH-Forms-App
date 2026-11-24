#!/usr/bin/env bash
# Opens the given server ports for this runner's address only (a /32 rule) and records each opened port for the ssh-close action.
# Needs INSTANCE, REGION, PORTS (separated by spaces) and GITHUB_ENV; the aws CLI must be signed in. It sets BMH_SSH_INSTANCE, BMH_SSH_REGION,
# BMH_SSH_RUNNER_CIDR and BMH_SSH_PORTS (only the ports this script opened) in GITHUB_ENV.
# A port that is already open to 0.0.0.0/0 (the production HTTPS port) is neither opened nor recorded, so it is never changed or closed.
set -euo pipefail

ip=$(curl -fsS --max-time 10 https://checkip.amazonaws.com | tr -d '[:space:]')
[[ "$ip" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || { echo "::error::Could not find the runner IPv4 address."; exit 1; }
printf 'BMH_SSH_INSTANCE=%s\nBMH_SSH_REGION=%s\nBMH_SSH_RUNNER_CIDR=%s/32\n' "$INSTANCE" "$REGION" "$ip" >> "$GITHUB_ENV"

port_states=$(aws lightsail get-instance-port-states --region "$REGION" --instance-name "$INSTANCE" --output json)
# A port is recorded only after its open call succeeded, so ssh-close closes exactly what was opened.
opened=''
for port in $PORTS; do
  if jq -e --argjson port "$port" '.portStates | any(.protocol == "tcp" and .fromPort <= $port and .toPort >= $port and ((.cidrs // []) | index("0.0.0.0/0")))' <<< "$port_states" > /dev/null; then
    echo "Port $port is already open to everyone; leaving it as it is."
    continue
  fi
  echo "Opening port $port for $ip/32."
  aws lightsail open-instance-public-ports --region "$REGION" --instance-name "$INSTANCE" \
    --port-info "fromPort=$port,toPort=$port,protocol=tcp,cidrs=$ip/32" > /dev/null
  opened="${opened:+$opened }$port"
  echo "BMH_SSH_PORTS=$opened" >> "$GITHUB_ENV"
done
