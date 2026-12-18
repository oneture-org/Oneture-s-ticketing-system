import os

import frappe
from frappe.utils.backups import new_backup

from oneture_email.s3_storage import client_and_bucket


def daily_backup():
    s3, bucket = client_and_bucket()
    backup = new_backup(ignore_files=False, force=True, compress=True)

    artifacts = [
        ("database", backup.backup_path_db),
        ("site-config", backup.backup_path_conf),
        ("public-files", backup.backup_path_files),
        ("private-files", backup.backup_path_private_files),
    ]
    for label, path in artifacts:
        if not path:
            if label in ("database", "site-config"):
                frappe.throw(f"Frappe did not produce the required {label} backup.")
            continue
        if not os.path.isfile(path):
            frappe.throw(f"Frappe backup artifact is missing: {label}.")

    timestamp = os.path.basename(backup.backup_path_db).split("-", 1)[0]
    prefix = f"backups/{frappe.local.site}/{timestamp}/"
    for _, path in artifacts:
        if path:
            s3.upload_file(path, bucket, prefix + os.path.basename(path))
