#!/usr/bin/env bash
set -euo pipefail

export HELPDESK_IMAGE=${1:?Provide the deployed Helpdesk image}
compose_file=${HELPDESK_COMPOSE_FILE:?Set the Helpdesk Compose file path}
project=${HELPDESK_COMPOSE_PROJECT:?Set the Helpdesk Compose project}
: "${HELPDESK_SITE:?Set the Frappe site name}"
export HELPDESK_COMPOSE_PROJECT HELPDESK_SITE
export HELPDESK_PUBLIC_DOMAIN=${HELPDESK_PUBLIC_DOMAIN:-ticketing.oneture.com}
export HELPDESK_PUBLIC_IPV4=${HELPDESK_PUBLIC_IPV4:-3.108.172.161}
export HELPDESK_DEPLOY_LOCK=${compose_file%.yml}.release.yml.lock

source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
runtime_dir=$(dirname -- "$compose_file")/.oneture-caddy
backend=$(docker compose -p "$project" -f "$compose_file" ps -q backend)
export HELPDESK_SITES_VOLUME
HELPDESK_SITES_VOLUME=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/home/frappe/frappe-bench/sites"}}{{.Name}}{{end}}{{end}}' "$backend")
export CADDY_CONFIG_REVISION
CADDY_CONFIG_REVISION=$(sha256sum "$source_dir/Caddyfile" | cut -d ' ' -f 1)
[[ -f $HELPDESK_DEPLOY_LOCK && -n $HELPDESK_SITES_VOLUME ]]

# Validate the candidate before replacing the persistent files on the host.
candidate=(docker compose -p oneture-caddy -f "$source_dir/compose.yml")
"${candidate[@]}" config --quiet
"${candidate[@]}" run --rm --no-deps caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile

mkdir -p "$runtime_dir"
for file in Caddyfile compose.yml cutover.sh; do
    install -m 0644 "$source_dir/$file" "$runtime_dir/$file.next"
    mv -f "$runtime_dir/$file.next" "$runtime_dir/$file"
done
proxy=(docker compose -p oneture-caddy -f "$runtime_dir/compose.yml")
"${proxy[@]}" up -d caddy
"${proxy[@]}" up -d --no-deps --force-recreate public-url
