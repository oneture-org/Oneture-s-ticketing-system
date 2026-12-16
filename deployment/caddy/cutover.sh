#!/usr/bin/env bash
set -euo pipefail

domain=${HELPDESK_PUBLIC_DOMAIN:?}
expected_ip=${HELPDESK_PUBLIC_IPV4:?}
site=${HELPDESK_SITE:?}
url="https://$domain"
exec 9</opt/oneture/deploy.lock

echo "Waiting for IPv4 DNS and trusted HTTPS for $domain."
while true; do
    resolved_ips=$(getent ahostsv4 "$domain" | awk '{print $1}' | sort -u) || true
    if [[ $resolved_ips == "$expected_ip" ]] && flock -s -n 9; then
        # Verify TLS with the public hostname while reaching Caddy on Docker's
        # network, so the check does not require routing through the public IP.
        if [[ $(realpath "sites/$domain") == "$(realpath "sites/$site")" ]] &&
            curl --noproxy '*' --silent --fail --max-time 5 \
                --connect-to "$domain:443:caddy:443" "$url/api/method/ping" | grep -q '"pong"'; then
            bench --site "$site" set-config host_name "$url"
            flock -u 9
            echo "HTTPS verified and Frappe public URL set to $url."
            exec sleep infinity
        fi
        flock -u 9
    fi
    sleep 30
done
