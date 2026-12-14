#!/usr/bin/env bash
set -euo pipefail

repository=${ECR_REPOSITORY_URI:-${HELPDESK_ECR_REPOSITORY_URI:?Set HELPDESK_ECR_REPOSITORY_URI on the Jenkins agent}}
compose_file=${HELPDESK_COMPOSE_FILE:?Set HELPDESK_COMPOSE_FILE to the absolute Compose file path}
project=${HELPDESK_COMPOSE_PROJECT:?Set HELPDESK_COMPOSE_PROJECT to the existing Compose project}
site=${HELPDESK_SITE:?Set HELPDESK_SITE to the Frappe site name}
health_url=${HELPDESK_HEALTH_URL:?Set HELPDESK_HEALTH_URL to the site health endpoint}
image=${1:?Provide the published image digest}

if [[ $compose_file != /* || ! -f $compose_file ]]; then
    echo 'HELPDESK_COMPOSE_FILE must be the absolute path to an existing Compose file.' >&2
    exit 1
fi

if [[ ! $repository =~ ^[0-9]{12}\.dkr\.ecr\.([a-z0-9-]+)\.amazonaws\.com/[a-z0-9._/-]+$ ]]; then
    echo 'Invalid Helpdesk ECR repository URI.' >&2
    exit 1
fi
region=${BASH_REMATCH[1]}
if [[ $image != "$repository@"* || ! ${image#"$repository@"} =~ ^sha256:[a-f0-9]{64}$ ]]; then
    echo 'Expected an image digest from the configured Helpdesk ECR repository.' >&2
    exit 1
fi

release_file="${compose_file%.yml}.release.yml"
compose=(docker compose -p "$project" -f "$compose_file")
current=("${compose[@]}")
if [[ -f $release_file ]]; then
    current+=(-f "$release_file")
fi
next=("${compose[@]}" -f "$release_file")
workers=(queue-short queue-long scheduler)
services=(backend frontend websocket "${workers[@]}")

exec 9>"$release_file.lock"
flock -n 9
export DOCKER_CONFIG
DOCKER_CONFIG=$(mktemp -d)
draft=
maintenance=0
cleanup() {
    local status=$?
    rm -rf "$DOCKER_CONFIG"
    if [[ -n $draft ]]; then rm -f "$draft"; fi
    if (( status != 0 && maintenance == 1 )); then
        echo 'Deployment stopped during maintenance. Inspect the failure before reopening the site.' >&2
    fi
}
trap cleanup EXIT

aws ecr get-login-password --region "$region" |
    docker login --username AWS --password-stdin "${repository%%/*}"
docker pull "$image"

draft=$(mktemp "$release_file.XXXXXX")
{
    printf 'services:\n'
    for service in configurator "${services[@]}"; do
        printf '  %s:\n    image: "%s"\n' "$service" "$image"
    done
} > "$draft"
"${compose[@]}" -f "$draft" config --quiet

"${current[@]}" exec -T backend bench --site "$site" set-maintenance-mode on
maintenance=1
"${current[@]}" stop "${workers[@]}"
"${current[@]}" exec -T backend bench --site "$site" backup

mv -f "$draft" "$release_file"
draft=
"${next[@]}" up -d --no-deps --force-recreate configurator
configurator=$("${next[@]}" ps -aq configurator)
[[ -n $configurator && $(timeout 120 docker wait "$configurator") == 0 ]]
"${next[@]}" up -d --no-deps backend
"${next[@]}" exec -T backend bench --site "$site" migrate
"${next[@]}" up -d --no-deps frontend websocket "${workers[@]}"
"${next[@]}" exec -T backend bench --site "$site" set-maintenance-mode off
maintenance=0

for attempt in {1..15}; do
    if curl --fail --silent --max-time 5 -H "Host: $site" "$health_url" >/dev/null; then
        running=$("${next[@]}" ps --status running --services)
        ready=true
        for service in "${services[@]}"; do
            if ! grep -Fxq "$service" <<< "$running"; then ready=false; fi
        done
        if [[ $ready == true ]]; then
            printf 'Deployed %s\n' "$image"
            exit 0
        fi
    fi
    sleep 2
done
echo 'Helpdesk did not pass the HTTP and container checks.' >&2
"${next[@]}" ps >&2
exit 1
