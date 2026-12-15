import frappe


def after_migrate():
    from oneture_email.install import ensure_schema

    ensure_schema()

    job_name = frappe.db.exists(
        "Scheduled Job Type",
        {"method": "frappe.email.doctype.email_account.email_account.pull"},
    )
    if not job_name:
        frappe.throw("Frappe's incoming email pull job was not found.")

    frappe.db.set_value(
        "Scheduled Job Type",
        job_name,
        {"frequency": "Cron", "cron_format": "*/2 * * * *"},
    )
