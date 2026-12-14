import hashlib

import frappe
from frappe.utils import escape_html

from oneture_email.config import address, field_pairs, settings, team_users
from oneture_email.notifications import dispatch


def workflow_kind(ticket):
    subject = (ticket.subject or "").lower()
    return "Absconding" if "abscond" in subject else "Offboarding" if "offboarding" in subject or "Offboarding" in (ticket.ticket_type or "") else "Onboarding" if "onboarding" in subject or ticket.ticket_type == "Employee Onboarding" else None


def create_departmental_tasks(ticket):
    if ticket.ticket_split_from or ticket.custom_workflow_spawned:
        return
    kind = workflow_kind(ticket)
    if not kind:
        return
    if address(ticket.raised_by) not in set(team_users("HR") + team_users("HROps")):
        ticket.add_comment("Info", "Departmental workflow was not started: requester must belong to HR or HROps.")
        return
    frappe.db.get_value("HD Ticket", ticket.name, "name", for_update=True)
    if frappe.db.get_value("HD Ticket", ticket.name, "custom_workflow_spawned"):
        return
    pairs = field_pairs(ticket.description)
    label = ticket.custom_full_name or ticket.custom_employee_code or ticket.subject
    created = []
    for spec in settings().workflow_tasks:
        if spec.workflow != kind:
            continue
        if spec.required_key and not pairs.get(spec.required_key.lower(), "").lower().startswith(spec.required_value.lower()):
            continue
        identity = hashlib.sha256(f"{ticket.name}:{kind}:{spec.task_key}".encode()).hexdigest()
        existing = frappe.db.get_value("HD Ticket", {"custom_workflow_key": identity}, "name")
        if existing:
            created.append(existing)
            continue
        keywords = [k.strip().lower() for k in (spec.allowed_fields or "").split(",") if k.strip()]
        selected = [(key, value) for key, value in pairs.items() if any(keyword in key for keyword in keywords)]
        rows = "".join(f"<tr><th>{escape_html(key)}</th><td>{escape_html(value)}</td></tr>" for key, value in selected)
        description = f"<p>{escape_html(kind)} request — parent #{escape_html(ticket.name)}</p><table border='1' cellpadding='6'>{rows}</table>"
        child = frappe.get_doc(dict(
            doctype="HD Ticket", subject=f"[{kind}] {spec.subject_label} - {label}"[:140], description=description,
            agent_group=spec.team, ticket_type=spec.ticket_type, raised_by=ticket.raised_by,
            priority="Urgent" if kind == "Absconding" else "High", email_account=settings().support_account,
            ticket_split_from=ticket.name, custom_workflow_key=identity, custom_email_initialized=1,
            custom_employee_code=ticket.custom_employee_code,
        ))
        child.flags.workflow_child = True
        child.insert(ignore_permissions=True)
        if spec.share_attachments:
            source_files = frappe.get_all(
                "File",
                filters={"attached_to_doctype": "HD Ticket", "attached_to_name": ticket.name},
                fields=["file_name", "file_url", "is_private"],
            )
            first_inbound = frappe.get_all(
                "Communication",
                filters={
                    "reference_doctype": "HD Ticket",
                    "reference_name": ticket.name,
                    "sent_or_received": "Received",
                },
                fields=["name"],
                order_by="creation asc",
                limit=1,
            )
            if first_inbound:
                source_files.extend(
                    frappe.get_all(
                        "File",
                        filters={
                            "attached_to_doctype": "Communication",
                            "attached_to_name": first_inbound[0].name,
                        },
                        fields=["file_name", "file_url", "is_private"],
                    )
                )
            copied = set()
            for file in source_files:
                identity = (file.file_url, file.file_name)
                if identity in copied:
                    continue
                copied.add(identity)
                frappe.get_doc(dict(doctype="File", attached_to_doctype="HD Ticket", attached_to_name=child.name, **file)).insert(ignore_permissions=True)
        created.append(child.name)
    ticket.db_set(dict(custom_workflow_kind=kind, custom_workflow_spawned=1), update_modified=False)
    ticket.add_comment("Info", "Departmental tickets created: " + ", ".join(created))
    dispatch(ticket, ticket.raised_by, "Workflow", f"workflow:{ticket.name}", body="<p>Departmental tickets created: " + escape_html(", ".join(created)) + ". Reply to each departmental thread for that task.</p>")


def update_parent(ticket_name, child_name):
    if not frappe.db.exists("HD Ticket", ticket_name) or not frappe.db.exists("HD Ticket", child_name):
        return
    frappe.db.get_value("HD Ticket", ticket_name, "name", for_update=True)
    parent = frappe.get_doc("HD Ticket", ticket_name)
    child = frappe.get_doc("HD Ticket", child_name)
    parent.add_comment("Info", f"Departmental ticket #{child.name} ({child.agent_group}): {child.status}")
    children = frappe.get_all("HD Ticket", filters={"ticket_split_from": parent.name}, fields=["status_category"])
    if children and all(c.status_category == "Resolved" for c in children) and parent.status not in ("Closed", "Resolved"):
        parent.status = "Resolved"
        parent.save(ignore_permissions=True)
    elif any(c.status_category != "Resolved" for c in children) and parent.status == "Resolved":
        parent.status = parent.ticket_reopen_status
        parent.save(ignore_permissions=True)
    frappe.db.commit()
