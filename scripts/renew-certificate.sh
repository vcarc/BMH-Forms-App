#!/usr/bin/env bash
# Gets the HTTPS certificate (first issue, or renewal when it is due), publishes it to Nginx and proves Nginx serves it. Run twice a day by the
# bmh-certificate@ timer, and once by the deploy playbook (infra/ansible/tasks/https.yml) on a new server; as the deployment user, through Docker.
#
# Every run does the same, so an earlier failure heals itself even when Certbot has nothing new to issue (its exit status is 0 when nothing was due,
# and a failed deploy hook would not change it):
#   1. certbot certonly --keep-until-expiring: issues, renews when due, or does nothing. No lock is held: ACME can take minutes.
#   2. Under the host lock: Certbot's current chain and key (its private folder .deploy/letsencrypt, never mounted into Nginx) are checked (the key
#      belongs to the certificate, the name matches, it is valid for a day more and, except on a test CA, it chains to a trusted root) and written as
#      ONE file, nginx/tls/bundle.pem, by a rename inside the same folder. A new bundle replaces the old one all at once. bundle.pem.good is the
#      last bundle that was SERVED and checked (made only after that check, never from an unverified bundle): it is what comes back on a failure.
#   3. Nginx loads it when it differs from what Nginx serves: `nginx -t` on the configuration that runs, a graceful reload, then the certificate that
#      answers for the domain (the name Nginx is asked for, over TLS) must be the published one. If it is not, the last known-good bundle comes back, Nginx
#      reloads it, and this script fails.
# The placeholder marker (nginx/tls/.placeholder) is removed only after a real certificate has been served.
# Settings: .deploy/environment (BMH_DOMAIN). BMH_ACME_SERVER (optional) names another ACME directory, for a test CA: its certificates are not trusted.
set -euo pipefail
# shellcheck source=scripts/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
bmh_locate
cd "$ROOT"
bmh_compose_files
[ -f "$STATE/environment" ] || die 'Missing .deploy/environment: the server is not configured. Run the Configure step first.'
set -a
# shellcheck source=/dev/null
. "$STATE/environment"
set +a
domain=${BMH_DOMAIN:?BMH_DOMAIN is missing from .deploy/environment}
[[ "$domain" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]] || die 'Invalid certificate domain.'
trust=yes
[ -z "${BMH_ACME_SERVER:-}" ] || trust=no
# A fixed name: the unit removes this container if the run is interrupted.
run_certbot() { dc run --rm --no-deps -T --name bmh-certbot "$@"; }

obtain() {
    local options=(certonly --webroot -w /var/www/certbot --cert-name "$domain" -d "$domain" --email "admin@$domain"
        --agree-tos --no-eff-email --keep-until-expiring --non-interactive)
    if [ "$trust" = no ]; then options+=(--server "$BMH_ACME_SERVER"); fi
    run_certbot certbot "${options[@]}"
}

# Runs in Certbot's container (root): checks Certbot's current certificate and publishes it. Prints `published` or `unchanged`, then the SHA-256
# fingerprint of the bundle that is published afterwards.
publish() {
    # shellcheck disable=SC2016  # the script runs in the container: its $ are not expanded here
    run_certbot --entrypoint sh certbot -ec '
        domain=$1 trust=$2
        live=/etc/letsencrypt/live/$domain
        [ -s "$live/fullchain.pem" ] && [ -s "$live/privkey.pem" ] || { echo "Certbot has no certificate for $domain." >&2; exit 1; }
        cert_key=$(openssl x509 -in "$live/fullchain.pem" -noout -pubkey) || { echo "The certificate could not be read." >&2; exit 1; }
        key=$(openssl pkey -in "$live/privkey.pem" -pubout) || { echo "The private key could not be read." >&2; exit 1; }
        [ "$cert_key" = "$key" ] || { echo "The private key does not belong to the certificate." >&2; exit 1; }
        openssl x509 -in "$live/fullchain.pem" -noout -checkend 86400 > /dev/null || { echo "The certificate expires within a day." >&2; exit 1; }
        host=$(openssl x509 -in "$live/fullchain.pem" -noout -checkhost "$domain") || { echo "The certificate could not be read." >&2; exit 1; }
        case $host in *"does match"*) ;; *) echo "The certificate is not for $domain." >&2; exit 1 ;; esac
        [ "$trust" = no ] || openssl verify -untrusted "$live/fullchain.pem" -verify_hostname "$domain" "$live/fullchain.pem" > /dev/null ||
            { echo "The certificate does not chain to a trusted root." >&2; exit 1; }
        fingerprint() { openssl x509 -in "$1" -noout -fingerprint -sha256 | sed "s/.*=//"; }
        umask 077
        new=/published/.bundle.new
        cat "$live/fullchain.pem" "$live/privkey.pem" > "$new"
        if [ -f /published/bundle.pem ] && cmp -s "$new" /published/bundle.pem; then
            rm -f "$new"
            echo unchanged
        else
            mv -f "$new" /published/bundle.pem
            echo published
        fi
        fingerprint /published/bundle.pem
    ' sh "$domain" "$trust"
}

# The certificate Nginx answers with for the domain (what a browser gets), or nothing.
served_fingerprint() {
    echo | timeout 15 openssl s_client -connect 127.0.0.1:443 -servername "$domain" 2> /dev/null |
        openssl x509 -noout -fingerprint -sha256 2> /dev/null | sed 's/.*=//' || true
}

reload_nginx() { dc exec -T nginx nginx -t && dc exec -T nginx nginx -s reload; }

# The reload is asynchronous: the new workers answer within moments.
wait_until_served() {
    local _
    for _ in 1 2 3 4 5 6 7 8 9 10; do
        [ "$(served_fingerprint)" != "$1" ] || return 0
        sleep 2
    done
    return 1
}

# After the bundle was served and checked: it becomes the known-good one.
mark_good() {
    run_certbot --entrypoint sh certbot -ec 'cp -p /published/bundle.pem /published/.good.new && mv -f /published/.good.new /published/bundle.pem.good'
}

restore_previous() {
    echo 'Putting the last known-good certificate bundle back.' >&2
    run_certbot --entrypoint sh certbot -ec '[ -f /published/bundle.pem.good ] && cp -p /published/bundle.pem.good /published/.bundle.restore && mv -f /published/.bundle.restore /published/bundle.pem' ||
        die 'There is no known-good certificate bundle to put back; Nginx keeps serving what it has loaded. Inspect nginx/tls.'
    reload_nginx || true
}

obtain
# Publication and reload are the only part that changes shared state: they run under the host lock, so no deploy or rollback reloads Nginx between them.
acquire_host_lock 600
output=$(publish)
result=$(printf '%s\n' "$output" | sed -n '1p')
published=$(printf '%s\n' "$output" | sed -n '2p')
[[ "$published" =~ ^([0-9A-F]{2}:){31}[0-9A-F]{2}$ ]] || die 'Could not read the fingerprint of the published certificate bundle.'
echo "The certificate bundle is $result."

if [ "$(served_fingerprint)" != "$published" ]; then
    echo 'Nginx does not serve the published certificate: reloading it.'
    if ! reload_nginx || ! wait_until_served "$published"; then
        echo 'Nginx did not serve the new certificate bundle.' >&2
        restore_previous
        exit 1
    fi
fi
echo 'Nginx serves the published certificate.'
mark_good
# A real certificate is served: from here on a deploy checks HTTPS strictly.
if [ "$trust" = yes ]; then rm -f "$ROOT/nginx/tls/.placeholder"; fi
