app_name = "oneture_email"
app_title = "Oneture Email"
app_publisher = "Oneture"
app_description = "Email workflows on Frappe Helpdesk"
app_license = "MIT"
required_apps = ["helpdesk"]

after_install = "oneture_email.install.after_install"
after_migrate = "oneture_email.scheduler.after_migrate"

override_doctype_class = {
    "HD Ticket": "oneture_email.ticket.EmailTicket",
    "Communication": "oneture_email.mail.EmailCommunication",
    "Email Account": "oneture_email.mail.EmailAccount",
}

doc_events = {
    "HD Ticket": {"on_trash": "oneture_email.notifications.delete_ticket_dispatches"},
    "Email Queue": {"before_insert": "oneture_email.threading.prepare_thread"},
    "ToDo": {
        "after_insert": "oneture_email.notifications.assignment_created",
        "on_update": "oneture_email.notifications.assignment_updated",
    },
    "User": {"after_insert": "oneture_email.install.customer_role"},
    "Notification Settings": {"validate": "oneture_email.install.assignment_notification_policy"},
    "Oneture Email Settings": {"validate": "oneture_email.install.validate_settings"},
}

scheduler_events = {
    "cron": {
        "* * * * *": ["oneture_email.notifications.flush_dispatches"],
        "0 2 * * *": ["oneture_email.backup.daily_backup"],
        "0 3 * * *": ["oneture_email.ticket_report.daily_report"],
    },
    "hourly": ["oneture_email.notifications.sla_warnings"],
}
