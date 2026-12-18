"""Small Frappe operations used by the deployment scripts inside the backend."""

import json
import sys
from pathlib import Path

import frappe
from frappe.utils.background_jobs import get_queue, get_queue_list, get_redis_conn, get_workers
from rq.suspension import is_suspended, resume, suspend

site, operation, *args = sys.argv[1:]
config_path = Path("sites") / site / "site_config.json"
config = json.loads(config_path.read_text())
read_setting = "allow_reads_during_maintenance"

if operation == "database-name":
    print(config["db_name"])
elif operation == "save-read-setting":
    print(json.dumps({read_setting: config[read_setting]} if read_setting in config else {}))
elif operation == "restore-read-setting":
    original = json.loads(args[0])
    if read_setting in original:
        config[read_setting] = original[read_setting]
    else:
        config.pop(read_setting, None)
    temporary = config_path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(config, indent=1) + "\n")
    temporary.chmod(config_path.stat().st_mode & 0o777)
    temporary.replace(config_path)
else:
    frappe.init(site=site, sites_path="sites")
    connection = get_redis_conn()
    if operation == "ready-for-deployment":
        if config.get("maintenance_mode") or is_suspended(connection):
            sys.exit("Site is already in maintenance or RQ is suspended.")
    elif operation == "drained":
        pending = sum(get_queue(queue).count for queue in get_queue_list())
        active = sum(bool(worker.get_current_job_id()) for worker in get_workers())
        print(f"Queued jobs: {pending}, active jobs: {active}")
        sys.exit(bool(pending or active))
    elif operation == "suspend":
        suspend(connection)
    elif operation == "resume":
        resume(connection)
    elif operation == "safe-to-restore":
        sys.exit(not (config.get("maintenance_mode") and is_suspended(connection)))
    elif operation == "discard-migration-jobs":
        # The dedicated Helpdesk queues were drained and suspended before migration.
        for queue in get_queue_list():
            get_queue(queue).empty()
    else:
        sys.exit(f"Unknown site operation: {operation}")
