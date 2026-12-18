# Shared deployment commands. Sourced by deploy.sh and rollback.sh.
pipeline_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
compose_file=${HELPDESK_COMPOSE_FILE:?Set HELPDESK_COMPOSE_FILE}
project=${HELPDESK_COMPOSE_PROJECT:?Set HELPDESK_COMPOSE_PROJECT}
site=${HELPDESK_SITE:?Set HELPDESK_SITE}
health_url=${HELPDESK_HEALTH_URL:?Set HELPDESK_HEALTH_URL}
[[ $compose_file == /* && -f $compose_file ]] || { echo 'Invalid Compose file.' >&2; exit 1; }
[[ $site =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*$ ]] || { echo 'Invalid Frappe site name.' >&2; exit 1; }

release_file="${compose_file%.yml}.release.yml"
recovery="${release_file}.recovery"
workers=(queue-short queue-long scheduler)
services=(backend frontend websocket "${workers[@]}")

# Read the current override on every command: deployment and rollback replace it.
dc() {
    local files=(-f "$compose_file")
    if [[ -f $release_file ]]; then files+=(-f "$release_file"); fi
    docker compose -p "$project" "${files[@]}" "$@"
}

bench() {
    dc exec -T backend bench --site "$site" "$@"
}

site_operation() {
    dc exec -T backend env/bin/python - "$site" "$@" < "$pipeline_dir/site_operations.py"
}

# The database password stays inside the MariaDB container.
database() {
    dc exec -T db sh -ec '
        export MYSQL_PWD="${MARIADB_ROOT_PASSWORD:-${MYSQL_ROOT_PASSWORD:?Missing MariaDB root password}}"
        exec "$@"
    ' sh "$@"
}

write_release() {
    local digest=$1 service
    printf 'services:\n'
    for service in configurator "${services[@]}"; do
        printf '  %s:\n    image: "%s"\n' "$service" "$digest"
    done
}

configure_release() {
    dc up -d --no-deps --force-recreate configurator || return 1
    local configurator
    configurator=$(dc ps -aq configurator) || return 1
    [[ -n $configurator && $(timeout 120 docker wait "$configurator") == 0 ]] || return 1
    dc up -d --no-deps --force-recreate backend
}

check_health() {
    local running service ready attempt
    for attempt in {1..30}; do
        if curl --fail --silent --max-time 5 -H "Host: $site" "$health_url" | grep -Eq '"message"[[:space:]]*:[[:space:]]*"pong"'; then
            running=$(dc ps --status running --services) || return 1
            ready=true
            for service in "${services[@]}"; do
                if ! grep -Fxq "$service" <<< "$running"; then ready=false; fi
            done
            if [[ $ready == true ]]; then return 0; fi
        fi
        sleep 2
    done
    echo 'Helpdesk did not pass the HTTP and container checks.' >&2
    dc ps >&2
    return 1
}

start_and_check() {
    bench set-maintenance-mode on || return 1
    bench set-config allow_reads_during_maintenance 1 --parse || return 1
    if [[ ${1:-recreate} == existing ]]; then
        dc start frontend websocket "${workers[@]}" || return 1
    else
        dc up -d --no-deps --force-recreate frontend websocket "${workers[@]}" || return 1
    fi
    check_health || return 1
    site_operation restore-read-setting "$(cat "$recovery/read-setting.json")"
}

start_cron_if_running_before() {
    if [[ -f $recovery/cron-running ]]; then dc start cron; fi
}

reopen_site() {
    local attempt
    for attempt in {1..3}; do
        if bench set-maintenance-mode off && site_operation resume; then return 0; fi
        sleep 2
    done
    return 1
}

set_phase() {
    printf '%s\n' "$1" > "$recovery/phase.tmp"
    mv -f "$recovery/phase.tmp" "$recovery/phase"
}
