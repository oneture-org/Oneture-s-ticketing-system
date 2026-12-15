import frappe


def after_migrate():
    from oneture_email.install import ensure_schema

    ensure_schema()

    # Frappe syncs its default schedules before running this hook.
    schedules = {
        "frappe.email.doctype.email_account.email_account.pull": "*/2 * * * *",
        "frappe.email.queue.flush": "* * * * *",
    }
    for method, cron_format in schedules.items():
        job_name = frappe.db.exists("Scheduled Job Type", {"method": method})
        if not job_name:
            frappe.throw(f"Scheduled job not found: {method}")

        frappe.db.set_value(
            "Scheduled Job Type",
            job_name,
            {"frequency": "Cron", "cron_format": cron_format},
        )
