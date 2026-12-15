import json

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def field(name, label, kind="Data", **kwargs):
    return dict(fieldname=name, label=label, fieldtype=kind, **kwargs)


def ensure_schema():
    if not frappe.db.exists("Module Def", "Oneture Email"):
        frappe.get_doc(dict(doctype="Module Def", module_name="Oneture Email", app_name="oneture_email")).insert(ignore_permissions=True)
    definitions = {
        "Oneture Email Route": dict(istable=1, fields=[
            field("recipient_email", "Recipient address", options="Email", in_list_view=1),
            field("ticket_type", "Ticket type", "Link", options="HD Ticket Type", in_list_view=1),
            field("team", "Team", "Link", options="HD Team", reqd=1, in_list_view=1),
            field("preferred_agent", "Preferred agent", "Link", options="HD Agent"),
        ]),
        "Oneture Email Workflow Task": dict(istable=1, fields=[
            field("workflow", "Workflow", "Select", options="Onboarding\nOffboarding\nAbsconding", reqd=1, in_list_view=1),
            field("task_key", "Task key", reqd=1, in_list_view=1),
            field("team", "Team", "Link", options="HD Team", reqd=1, in_list_view=1),
            field("ticket_type", "Ticket type", "Link", options="HD Ticket Type", reqd=1),
            field("subject_label", "Subject label", reqd=1),
            field("required_key", "Conditional field"),
            field("required_value", "Conditional value"),
            field("allowed_fields", "Included field keywords", "Small Text", description="Comma-separated keywords. Only matching fields are included."),
            field("share_attachments", "Copy parent attachments", "Check", default=0),
        ]),
        "Oneture Email Settings": dict(issingle=1, fields=[
            field("enabled", "Enabled", "Check", default=1),
            field("support_account", "Support mailbox", "Link", options="Email Account", reqd=1),
            field("intake_from", "Accept new email from", "Datetime", description="Older mailbox history is ignored; existing tickets are retained."),
            field("fallback_team", "Fallback team", "Link", options="HD Team", reqd=1),
            field("default_ticket_type", "Default ticket type", "Link", options="HD Ticket Type", reqd=1),
            field("default_priority", "Default priority", "Link", options="HD Ticket Priority", reqd=1),
            field("acknowledge_new_tickets", "Acknowledge new requests", "Check", default=1),
            field("reopen_closed_tickets", "Reopen closed tickets on requester reply", "Check", default=0),
            field("sla_warning_hours", "SLA warning window (hours)", "Int", default=4),
            field("routes", "Routing rules", "Table", options="Oneture Email Route"),
            field("workflow_tasks", "Departmental workflow tasks", "Table", options="Oneture Email Workflow Task"),
        ]),
        "Oneture Email Dispatch": dict(autoname="hash", track_changes=1, fields=[
            field("event_key", "Notification identity", unique=1, read_only=1),
            field("ticket", "Ticket", "Link", options="HD Ticket", reqd=1, in_list_view=1),
            field("communication", "Incoming message", "Link", options="Communication"),
            field("recipient", "Recipient", options="Email", reqd=1, in_list_view=1),
            field("cc", "CC recipients", "Small Text"),
            field("kind", "Notification", "Select", options="Assignment\nAcknowledgement\nReply\nStatus\nRejected\nSLA\nWorkflow", reqd=1, in_list_view=1),
            field("state", "State", "Select", options="Pending\nQueued\nError\nSkipped", default="Pending", reqd=1, in_list_view=1),
            field("subject", "Subject"), field("body", "Body", "Long Text"),
            field("email_queue", "Email queue", "Link", options="Email Queue", read_only=1),
            field("attempts", "Queue attempts", "Int", read_only=1),
            field("next_attempt", "Next attempt", "Datetime", read_only=1),
            field("error", "Last error", "Long Text", read_only=1),
        ]),
    }
    for name, definition in definitions.items():
        if not frappe.db.exists("DocType", name):
            data = dict(doctype="DocType", name=name, module="Oneture Email", custom=1, **definition)
            if not definition.get("istable"):
                data["permissions"] = [dict(role="System Manager", read=1, write=1, create=1, delete=0, report=1, export=1)]
            frappe.get_doc(data).insert(ignore_permissions=True)
        else:
            doc = frappe.get_doc("DocType", name)
            existing_fields = {df.fieldname for df in doc.fields}
            missing = [df for df in definition["fields"] if df["fieldname"] not in existing_fields]
            if missing:
                for df in missing:
                    doc.append("fields", df)
                doc.save(ignore_permissions=True)
    create_custom_fields({
        "Email Account": [field("custom_email_last_uid", "Last processed email UID", "Int", read_only=1, hidden=1, no_copy=1)],
        "Communication": [
            field("custom_email_original_content", "Original email body", "Long Text", read_only=1, hidden=1, permlevel=8, no_copy=1),
            field("custom_email_processed", "Email workflow processed", "Check", read_only=1, hidden=1, no_copy=1),
            field("custom_email_actor", "Email actor", "Select", options="\nRequester\nAgent\nOther", read_only=1, no_copy=1),
            field("custom_email_authenticated", "Sender authenticated by mailbox", "Check", read_only=1, hidden=1, no_copy=1),
            field("custom_email_message_key", "Incoming message identity", unique=1, read_only=1, hidden=1, no_copy=1),
        ],
        "HD Ticket": [
            field("custom_email_initialized", "Email intake initialized", "Check", read_only=1, hidden=1, no_copy=1),
            field("custom_workflow_kind", "Departmental workflow", "Select", options="\nOnboarding\nOffboarding\nAbsconding", read_only=1, no_copy=1),
            field("custom_workflow_key", "Workflow task identity", unique=1, read_only=1, hidden=1, no_copy=1),
            field("custom_workflow_spawned", "Departmental tasks created", "Check", read_only=1, hidden=1, no_copy=1),
        ],
    }, update=True)


def validate_settings(doc, method=None):
    seen = set()
    for row in doc.routes:
        if not row.recipient_email and not row.ticket_type:
            frappe.throw("Each routing rule needs a recipient address or ticket type.")
        if row.preferred_agent and not frappe.db.exists("HD Team Member", {"parent": row.team, "user": row.preferred_agent}):
            frappe.throw(f"Preferred agent must belong to {row.team}.")
        key = (row.recipient_email or "", row.ticket_type or "")
        if key in seen:
            frappe.throw("Duplicate email routing rule.")
        seen.add(key)
    seen = set()
    for row in doc.workflow_tasks:
        key = (row.workflow, row.task_key)
        if key in seen:
            frappe.throw("Workflow task keys must be unique within each workflow.")
        if bool(row.required_key) != bool(row.required_value):
            frappe.throw("Conditional workflow fields need both a field and a value.")
        seen.add(key)


def after_install():
    ensure_schema()


def configure(account_name=None):
    """Apply the reviewed configuration once; subsequent runs preserve operator settings."""
    from oneture_email.config import support_account_name

    ensure_schema()
    settings = frappe.get_single("Oneture Email Settings")
    account_name = support_account_name(settings.support_account or account_name)
    if not settings.support_account:
        settings.update(dict(enabled=1, support_account=account_name, fallback_team="IT", default_ticket_type="Unspecified", default_priority="Medium", acknowledge_new_tickets=1, reopen_closed_tickets=0, sla_warning_hours=4))
        teams = {
            "HR": ["Employee Onboarding", "Employee Offboarding / Exit Clearance", "HR Document / Letter Request", "Leave / Attendance Query", "Payroll / Reimbursement"],
            "HROps": ["Keka ID Creation"],
            "IT": ["ID / Access Card Request", "New Laptop / Workstation Setup", "Laptop / Hardware Issue", "Hardware Upgrade / Peripheral Request", "Software / License Request", "Access / Software Issue", "VPN / Internet Issue", "Internet / LAN Access", "IT Offboarding / Asset Return"],
            "DevOps": ["Amazon ID Creation", "Amazon Resource Creation", "GitHub Access", "Kiro Access", "CI/CD & Deployment Issue", "Database Backup Request", "VPN / Network Access", "DevOps Offboarding / Access Revocation"],
        }
        for team, types in teams.items():
            for ticket_type in types:
                settings.append("routes", dict(team=team, ticket_type=ticket_type))
        specs = [
            ("Onboarding", "induction", "HR", "Employee Onboarding", "Induction Formalities", "name,email,role,designation,department,joining,doj,manager,location,phone,mobile,contact,pan,aadhar,bank,pf", "", ""),
            ("Onboarding", "keka", "HROps", "Keka ID Creation", "Keka ID Creation", "name,email,role,designation,department,joining,doj,manager,keka,id,location", "", ""),
            ("Onboarding", "id-card", "IT", "ID / Access Card Request", "Office ID Creation", "name,joining,doj,department,role,location,id card,phone,mobile,contact", "", ""),
            ("Onboarding", "laptop", "IT", "New Laptop / Workstation Setup", "Laptop Request", "name,joining,doj,department,role,laptop,work mode,address,shipping,location,phone,mobile,contact", "laptop required", "yes"),
        ]
        for kind in ("Offboarding", "Absconding"):
            specs.extend([
                (kind, "exit", "HR", "Employee Offboarding / Exit Clearance", "Exit Formalities", "name,code,email,leaving,lwd,last working,exit,abscond,reason,department,manager", "", ""),
                (kind, "payroll", "HROps", "Keka ID Creation", "Keka Exit & Payroll", "name,code,email,leaving,lwd,last working,exit,abscond,reason,department,manager,keka,payroll,fnf", "", ""),
                (kind, "access", "DevOps", "DevOps Offboarding / Access Revocation", "Revoke System Access", "name,code,email,leaving,lwd,last working,exit,abscond,reason,department,manager,access,keka", "", ""),
                (kind, "assets", "IT", "IT Offboarding / Asset Return", "Recover Laptop & Assets", "name,code,leaving,lwd,last working,exit,abscond,mode,address,shipping,phone,mobile,contact,laptop,asset,id card", "", ""),
            ])
        for kind, key, team, ticket_type, label, allowed, condition_key, condition_value in specs:
            settings.append("workflow_tasks", dict(workflow=kind, task_key=key, team=team, ticket_type=ticket_type, subject_label=label, allowed_fields=allowed, required_key=condition_key, required_value=condition_value))
        settings.save(ignore_permissions=True)
    for name in frappe.get_all("Server Script", pluck="name"):
        frappe.db.set_value("Server Script", name, "disabled", 1)
    for name in frappe.get_all("Assignment Rule", filters={"document_type": "HD Ticket"}, pluck="name"):
        frappe.db.set_value("Assignment Rule", name, "disabled", 1)
    for team in frappe.get_all("HD Team", filters={"disabled": 0}, fields=["name", "assignment_rule"]):
        rule = frappe.get_doc("Assignment Rule", team.assignment_rule)
        rule.disabled = 0
        rule.assign_condition = f"status == 'Open' and agent_group == {team.name!r} and not custom_preferred_agent"
        rule.unassign_condition = f"agent_group != {team.name!r}"
        rule.close_condition = "status == 'Closed'"
        rule.users = []
        for user in frappe.get_all("HD Team Member", filters={"parent": team.name}, pluck="user"):
            rule.append("users", dict(user=user))
        rule.save(ignore_permissions=True)
    hd = frappe.get_single("HD Settings")
    hd.update(dict(default_ticket_type="Unspecified", default_priority="Medium", send_acknowledgement_email=0, enable_reply_email_to_agent=0, enable_email_ticket_feedback=0, auto_update_status=0))
    hd.save(ignore_permissions=True)
    for account in frappe.get_all("Email Account", fields=["name", "email_id"]):
        active = account.name == settings.support_account
        frappe.db.set_value("Email Account", account.name, dict(enable_incoming=int(active), enable_outgoing=int(active), default_incoming=int(active), default_outgoing=int(active), enable_auto_reply=0, always_use_account_email_id_as_sender=1))
    for name in frappe.get_all("Notification Settings", pluck="name"):
        frappe.db.set_value("Notification Settings", name, "enable_email_assignment", 0)
    for name in frappe.get_all("Scheduled Job Type", filters={"server_script": ["is", "set"]}, pluck="name"):
        frappe.db.set_value("Scheduled Job Type", name, "stopped", 1)
    frappe.clear_cache()
    frappe.db.commit()
    return dict(configured=True, mailbox=settings.support_account, teams=frappe.get_all("HD Team", pluck="name"))


def customer_role(doc, method=None):
    if doc.user_type == "Website User" and not any(
        row.role == "HD Customer" for row in doc.roles
    ):
        doc.add_roles("HD Customer")


def assignment_notification_policy(doc, method=None):
    from oneture_email.config import enabled
    if enabled():
        doc.enable_email_assignment = 0
        doc.set("email_notification_types", [row for row in doc.email_notification_types if row.notification_type != "Assignment"])


def normalize_notification_preferences():
    for name in frappe.get_all("Notification Settings", pluck="name"):
        doc = frappe.get_doc("Notification Settings", name)
        assignment_notification_policy(doc)
        doc.save(ignore_permissions=True)
    frappe.clear_cache()
    frappe.db.commit()


def export_configuration():
    """Export reversible configuration without mailbox passwords or site secrets."""
    data = {doctype: frappe.get_all(doctype, fields=["*"]) for doctype in ("Server Script", "Assignment Rule", "Assignment Rule User", "HD Team", "HD Team Member", "Notification Settings", "Scheduled Job Type")}
    data["HD Settings"] = frappe.get_single("HD Settings").as_dict()
    data["Email Account"] = frappe.get_all("Email Account", fields=["name", "email_id", "enable_incoming", "enable_outgoing", "default_incoming", "default_outgoing", "enable_auto_reply", "always_use_account_email_id_as_sender"])
    return json.dumps(data, default=str)
