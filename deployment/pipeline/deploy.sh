#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/runtime.sh"

repository=${ECR_REPOSITORY_URI:-${HELPDESK_ECR_REPOSITORY_URI:?Set HELPDESK_ECR_REPOSITORY_URI}}
image=${1:?Provide the published image digest}
previous_image_file=${2:-}
backup_bucket=${BACKUP_S3_BUCKET:-}
backup_region=${BACKUP_AWS_REGION:-}

if [[ ! $repository =~ ^[0-9]{12}\.dkr\.ecr\.([a-z0-9-]+)\.amazonaws\.com/[a-z0-9._/-]+$ ]]; then
    echo 'Invalid Helpdesk ECR repository URI.' >&2
    exit 1
fi
region=${BASH_REMATCH[1]}
if [[ $image != "$repository@"* || ! ${image#"$repository@"} =~ ^sha256:[a-f0-9]{64}$ ]]; then
    echo 'Expected an image digest from the configured Helpdesk ECR repository.' >&2
    exit 1
fi
if [[ -n $backup_bucket && -z $backup_region || -z $backup_bucket && -n $backup_region ]]; then
    echo 'Set both BACKUP_S3_BUCKET and BACKUP_AWS_REGION, or leave both unset.' >&2
    exit 1
fi

exec 9>"$release_file.lock"
flock -w 30 9
umask 077
if [[ -e $recovery ]]; then
    echo "Unfinished deployment recovery exists: $recovery" >&2
    exit 1
fi
mkdir "$recovery"
set_phase prepared
export DOCKER_CONFIG
DOCKER_CONFIG=$(mktemp -d)

cleanup() {
    local status=$? phase
    trap - EXIT HUP INT TERM
    phase=$(cat "$recovery/phase")
    if (( status == 0 )) || [[ $phase == prepared ]]; then
        rm -rf "$recovery"
    elif bash "$pipeline_dir/rollback.sh" "$image"; then
        rm -rf "$recovery"
    fi
    rm -rf "$DOCKER_CONFIG"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP

prepare_release() {
    local previous_backend previous_image previous_id
    previous_backend=$(dc ps -q backend)
    previous_image=$(docker inspect --type container --format '{{.Config.Image}}' "$previous_backend")
    if [[ ! $previous_image =~ @sha256:[a-f0-9]{64}$ ]]; then
        previous_id=$(docker inspect --type container --format '{{.Image}}' "$previous_backend")
        previous_image=$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$previous_id" |
            awk -v prefix="$repository@sha256:" 'index($0, prefix) == 1 && !found++ { print }')
    fi
    [[ $previous_image == "$repository@"* && $previous_image =~ @sha256:[a-f0-9]{64}$ ]]
    write_release "$previous_image" > "$recovery/previous.yml"
    printf '%s\n' "$previous_image" > "$recovery/previous-image.txt"
    if [[ -n $previous_image_file ]]; then cp "$recovery/previous-image.txt" "$previous_image_file"; fi

    aws ecr get-login-password --region "$region" |
        docker login --username AWS --password-stdin "${repository%%/*}"
    docker pull "$image"
    docker image inspect "$previous_image" >/dev/null || docker pull "$previous_image"
    write_release "$image" > "$recovery/candidate.yml"
    docker compose -p "$project" -f "$compose_file" -f "$recovery/candidate.yml" config --quiet
    check_health
    site_operation ready-for-deployment
    site_operation save-read-setting > "$recovery/read-setting.json"
    database mariadb --user=root --execute 'SELECT 1' >/dev/null
    if dc ps --status running --services | grep -Fxq cron; then touch "$recovery/cron-running"; fi
}

pause_application() {
    set_phase maintenance
    dc stop scheduler
    if [[ -f $recovery/cron-running ]]; then dc stop cron; fi
    bench set-maintenance-mode on
    dc stop frontend websocket
    local attempt
    for attempt in {1..60}; do
        if site_operation drained; then break; fi
        if (( attempt == 60 )); then return 1; fi
        sleep 2
    done
    dc stop -t 120 queue-short queue-long
    set_phase queues-suspended
    site_operation suspend
}

backup_application() {
    local db_name
    db_name=$(site_operation database-name)
    [[ $db_name =~ ^[a-zA-Z0-9_]+$ ]]
    # Include DROP/CREATE so tables introduced by a failed migration are removed.
    database mariadb-dump --user=root --single-transaction --quick --routines --events --triggers \
        --add-drop-database --databases "$db_name" | gzip > "$recovery/database.sql.gz"
    gzip -t "$recovery/database.sql.gz"
    dc exec -T backend sh -ec 'cd "sites/$1"; tar -cf - site_config.json public private/files' sh "$site" > "$recovery/site.tar"
    tar -tf "$recovery/site.tar" >/dev/null
    set_phase snapshot-ready
}

migrate_candidate() {
    set_phase switching-image
    mv -f "$recovery/candidate.yml" "$release_file"
    configure_release
    set_phase migrating
    if [[ -n $backup_bucket ]]; then
        bench set-config backup_s3_bucket "$backup_bucket"
        bench set-config backup_aws_region "$backup_region"
    fi
    bench migrate
}

promote_candidate() {
    set_phase promoting
    if ! bash "$pipeline_dir/promote.sh" "$image"; then
        bash "$pipeline_dir/promote.sh" "$image"
    fi
}

# All steps share the deployment lock and the same pre-migration backup.
prepare_release
pause_application
backup_application
migrate_candidate
start_and_check
promote_candidate
start_cron_if_running_before
set_phase opening
reopen_site
printf 'Deployed and promoted %s\n' "$image"
