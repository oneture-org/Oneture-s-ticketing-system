#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/runtime.sh"

# Invoked by deploy.sh while its deployment lock is still held.
image=${1:?Provide the failed candidate image}
flock -n 9
phase=$(cat "$recovery/phase")
case "$phase" in
    maintenance|queues-suspended|snapshot-ready|switching-image|migrating|promoting|opening) ;;
    *) echo "Unrecognized recovery phase: $phase" >&2; exit 1 ;;
esac

# The previous snapshot must never overwrite requests accepted after reopening.
if [[ $phase == opening ]]; then
    if ! site_operation safe-to-restore; then
        echo "Reopening was attempted. Recovery snapshot retained at $recovery." >&2
        exit 1
    fi
fi

failed_recovery() {
    local status=$?
    if (( status != 0 )); then
        echo "Rollback failed; recovery snapshot retained at $recovery" >&2
        bench set-maintenance-mode on || true
        dc stop frontend websocket "${workers[@]}" || true
    fi
}
trap failed_recovery EXIT

echo 'Restoring previous working release.' >&2
case "$phase" in
    migrating|promoting|opening)
        if [[ -f $recovery/cron-running ]]; then dc stop cron; fi
        dc stop -t 120 frontend websocket "${workers[@]}"
        dc stop backend
        gzip -dc "$recovery/database.sql.gz" | database mariadb --user=root
        ;;
esac

case "$phase" in
    switching-image|migrating|promoting|opening)
        cp "$recovery/previous.yml" "$recovery/restore.yml"
        mv -f "$recovery/restore.yml" "$release_file"
        configure_release
        ;;
esac

case "$phase" in
    migrating|promoting|opening)
        dc exec -T backend sh -ec '
            cd "sites/$1"
            rm -rf public private/files
            tar -xf -
        ' sh "$site" < "$recovery/site.tar"
        site_operation discard-migration-jobs
        bench clear-cache
        ;;
esac

case "$phase" in
    maintenance|queues-suspended|snapshot-ready) start_and_check existing ;;
    *) start_and_check ;;
esac
start_cron_if_running_before
reopen_site

echo 'Previous release restored and health check passed.' >&2
if [[ $phase == promoting || $phase == opening ]]; then
    bash "$pipeline_dir/promote.sh" "$image" --undo || echo 'ECR tag cleanup failed; inspect candidate tags.' >&2
fi
