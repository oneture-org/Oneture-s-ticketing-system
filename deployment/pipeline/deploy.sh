#!/usr/bin/env bash
set -euo pipefail

repository=${ECR_REPOSITORY_URI:-${HELPDESK_ECR_REPOSITORY_URI:?Set HELPDESK_ECR_REPOSITORY_URI on the Jenkins agent}}
compose_file=${HELPDESK_COMPOSE_FILE:?Set HELPDESK_COMPOSE_FILE to the absolute Compose file path}
project=${HELPDESK_COMPOSE_PROJECT:?Set HELPDESK_COMPOSE_PROJECT to the existing Compose project}
site=${HELPDESK_SITE:?Set HELPDESK_SITE to the Frappe site name}
health_url=${HELPDESK_HEALTH_URL:?Set HELPDESK_HEALTH_URL to the site health endpoint}
image=${1:?Provide the published image digest}
previous_image_file=${2:-}
backup_bucket=${BACKUP_S3_BUCKET:-}
backup_region=${BACKUP_AWS_REGION:-}

if [[ -n $backup_bucket || -n $backup_region ]]; then
    if [[ -z $backup_bucket || -z $backup_region ]]; then
        echo 'Set both BACKUP_S3_BUCKET and BACKUP_AWS_REGION, or leave both unset.' >&2
        exit 1
    fi
fi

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
exec 9>"$release_file.lock"
flock -w 30 9
compose=(docker compose -p "$project" -f "$compose_file")
current=("${compose[@]}")
if [[ -f $release_file ]]; then
    current+=(-f "$release_file")
fi
next=("${compose[@]}" -f "$release_file")
workers=(queue-short queue-long scheduler)
services=(backend frontend websocket "${workers[@]}")

export DOCKER_CONFIG
DOCKER_CONFIG=$(mktemp -d)
draft=
previous_release=
release_existed=0
maintenance=0
migration_started=0
cleanup() {
    local status=$?
    local rollback_ok=1
    local configurator wait_status running healthy service attempt
    trap - EXIT
    rm -rf "$DOCKER_CONFIG" || true
    if [[ -n $draft ]]; then rm -f "$draft" || true; fi

    if (( status != 0 && maintenance == 1 && migration_started == 0 )); then
        echo 'Failure before migration; restoring the previous release.' >&2
        if (( release_existed == 1 )); then
            if [[ -n $previous_release && -f $previous_release ]] && mv -f "$previous_release" "$release_file"; then
                previous_release=
            else
                rollback_ok=0
            fi
        elif ! rm -f "$release_file"; then
            rollback_ok=0
        fi

        if (( rollback_ok == 1 )); then
            if ! "${current[@]}" up -d --no-deps --force-recreate configurator; then
                rollback_ok=0
            else
                configurator=$("${current[@]}" ps -aq configurator || true)
                if [[ -z $configurator ]]; then
                    rollback_ok=0
                else
                    wait_status=$(timeout 120 docker wait "$configurator" 2>/dev/null) || rollback_ok=0
                    if [[ ${wait_status:-} != 0 ]]; then rollback_ok=0; fi
                fi
            fi
        fi

        if (( rollback_ok == 1 )) && ! "${current[@]}" up -d --no-deps --force-recreate backend; then
            rollback_ok=0
        fi
        if (( rollback_ok == 1 )) && ! "${current[@]}" up -d --no-deps --force-recreate frontend websocket "${workers[@]}"; then
            rollback_ok=0
        fi
        if (( rollback_ok == 1 )); then
            running=$("${current[@]}" ps --status running --services) || rollback_ok=0
            for service in "${services[@]}"; do
                if ! grep -Fxq "$service" <<< "${running:-}"; then rollback_ok=0; fi
            done
        fi
        if (( rollback_ok == 1 )) && ! "${current[@]}" exec -T backend bench --site "$site" mariadb -e 'SELECT 1' >/dev/null; then
            rollback_ok=0
        fi
        if (( rollback_ok == 1 )); then
            if "${current[@]}" exec -T backend bench --site "$site" set-maintenance-mode off; then
                maintenance=0
            else
                rollback_ok=0
            fi
        fi
        if (( rollback_ok == 1 )); then
            healthy=0
            for attempt in {1..15}; do
                if curl --fail --silent --max-time 5 -H "Host: $site" "$health_url" >/dev/null; then
                    healthy=1
                    break
                fi
                sleep 2
            done
            if (( healthy == 0 )); then
                rollback_ok=0
                if "${current[@]}" exec -T backend bench --site "$site" set-maintenance-mode on; then
                    maintenance=1
                fi
            fi
        fi

        if (( rollback_ok == 1 )); then
            echo 'Previous release restored and health check passed.' >&2
        else
            echo 'Pre-migration rollback did not complete cleanly. The site may remain in maintenance; inspect before reopening it.' >&2
            if [[ -n $previous_release && -f $previous_release ]]; then
                echo "Previous release snapshot: $previous_release" >&2
            fi
        fi
    elif (( status != 0 && migration_started == 1 )); then
        echo 'Migration was started; automatic rollback was not attempted.' >&2
        if [[ -n $previous_release && -f $previous_release ]]; then
            echo "Previous release snapshot: $previous_release" >&2
        fi
        if (( maintenance == 1 )); then
            echo 'The site remains in maintenance mode for manual recovery.' >&2
        fi
    fi

    if [[ -n $previous_release && -f $previous_release ]] && { (( status == 0 )) || (( migration_started == 0 && maintenance == 0 )); }; then
        rm -f "$previous_release" || true
    fi
    exit "$status"
}
trap cleanup EXIT

if [[ -f $release_file ]]; then
    release_existed=1
    previous_release=$(mktemp "$release_file.previous.XXXXXX")
    cp -p "$release_file" "$previous_release"
fi

if [[ -n $previous_image_file ]]; then
    previous_backend=$("${current[@]}" ps -q backend)
    previous_image=$(docker inspect --type container --format '{{.Config.Image}}' "$previous_backend")
    if [[ ! $previous_image =~ @sha256:[a-f0-9]{64}$ ]]; then
        previous_id=$(docker inspect --type container --format '{{.Image}}' "$previous_backend")
        previous_digest=$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$previous_id" |
            awk -v prefix="$repository@sha256:" 'index($0, prefix) == 1 && !found++ { print }')
        previous_image=${previous_digest:-$previous_id}
    fi
    printf '%s\n' "$previous_image" > "$previous_image_file"
fi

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

if [[ -n $backup_bucket ]]; then
    "${current[@]}" exec -T backend bench --site "$site" set-config backup_s3_bucket "$backup_bucket"
    "${current[@]}" exec -T backend bench --site "$site" set-config backup_aws_region "$backup_region"
fi

maintenance=1
"${current[@]}" exec -T backend bench --site "$site" set-maintenance-mode on
"${current[@]}" stop "${workers[@]}"
"${current[@]}" exec -T backend bench --site "$site" backup

mv -f "$draft" "$release_file"
draft=
"${next[@]}" up -d --no-deps --force-recreate configurator
configurator=$("${next[@]}" ps -aq configurator)
[[ -n $configurator && $(timeout 120 docker wait "$configurator") == 0 ]]
"${next[@]}" up -d --no-deps backend
migration_started=1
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
