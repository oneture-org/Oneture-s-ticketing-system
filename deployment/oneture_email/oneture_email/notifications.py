import hashlib

import frappe
from frappe import _
from redis.exceptions import LockError
from frappe.utils import add_to_date, escape_html, now_datetime

from oneture_email.config import address, addresses, assigned_users, enabled, settings, team_users


def email_list(values):
    if isinstance(values, str):
        values = [values]
    return list(dict.fromkeys(email for value in (values or []) for email in addresses(value)))


def cc_participants(values, recipient):
    support = frappe.db.get_value("Email Account", settings().support_account, "email_id")
    excluded = {address(recipient), address(support)}
    return [email for email in email_list(values) if email not in excluded]


def dispatch(ticket, recipient, kind, event, communication=None, body=None, cc=None):
    recipient = address(recipient)
    if not recipient or "@" not in recipient:
        return
    if kind == "Assignment" and redundant_parent_assignment(ticket, recipient):
        return
    cc = cc_participants(cc, recipient)
    key = hashlib.sha256(f"{event}:{recipient}:{','.join(sorted(cc))}".encode()).hexdigest()[:40]
    # Serialize dispatch creation with Frappe's ticket deletion.
    if not frappe.db.get_value("HD Ticket", ticket.name, "name", for_update=True):
        return
    if frappe.db.exists("Oneture Email Dispatch", key):
        return
    frappe.get_doc(dict(
        doctype="Oneture Email Dispatch", name=key, event_key=key, ticket=str(ticket.name),
        communication=communication.name if communication else None,
        recipient=recipient, cc=", ".join(cc), kind=kind, state="Pending", body=body,
        subject=f"[#{ticket.name}] {ticket.subject}",
    )).insert(ignore_permissions=True, set_name=key)
    frappe.enqueue("oneture_email.notifications.flush_dispatches", enqueue_after_commit=True)


def delete_ticket_dispatches(ticket, method=None):
    """Remove internal dispatch records as part of the ticket deletion."""
    dispatches = frappe.qb.get_query(
        "Oneture Email Dispatch",
        filters={"ticket": ticket.name},
        fields=["name", "email_queue"],
        order_by="name",
        for_update=True,
    ).run(as_dict=True)
    for dispatch in dispatches:
        if not dispatch.email_queue:
            continue
        status = frappe.db.get_value(
            "Email Queue", dispatch.email_queue, "status", for_update=True
        )
        if status is not None and status != "Sent":
            frappe.throw(
                _("Cannot delete ticket {0} while Email Queue entry {1} is {2}. Review the email queue and try again.").format(
                    ticket.name, dispatch.email_queue, _(status)
                )
            )
    if dispatches:
        frappe.db.delete(
            "Oneture Email Dispatch", {"name": ["in", [row.name for row in dispatches]]}
        )


def redundant_parent_assignment(ticket, recipient):
    from oneture_email.workflows import workflow_kind

    return (
        not ticket.ticket_split_from
        and address(recipient) == address(ticket.raised_by)
        and bool(workflow_kind(ticket))
        and address(ticket.raised_by) in set(team_users("HR") + team_users("HROps"))
    )


def assignment_created(doc, method=None):
    if not enabled() or doc.reference_type != "HD Ticket" or not doc.allocated_to:
        return
    ticket = frappe.get_doc("HD Ticket", doc.reference_name)
    # The first email acknowledgment is addressed to the requester and copies
    # the assigned team. Avoid sending a second, separate assignment thread.
    if (
        settings().acknowledge_new_tickets
        and ticket.email_account == settings().support_account
        and not ticket.custom_email_initialized
        and not ticket.ticket_split_from
    ):
        return
    dispatch(ticket, doc.allocated_to, "Assignment", f"assignment:{doc.name}")


def assignment_updated(doc, method=None):
    if not enabled() or doc.reference_type != "HD Ticket" or doc.status != "Open":
        return
    previous = doc.get_doc_before_save()
    if previous and previous.status != "Open":
        ticket = frappe.get_doc("HD Ticket", doc.reference_name)
        dispatch(ticket, doc.allocated_to, "Assignment", f"assignment-reopened:{doc.name}:{doc.modified}")


def render(dispatch_doc, ticket):
    esc = lambda value: escape_html(str(value or ""))
    # Status replies with notes carry the status from when the command ran.
    status_label = f" | Status: {esc(ticket.status)}"
    if dispatch_doc.kind == "Status" and dispatch_doc.body:
        status_label = ""
    header = (
        f"<p><strong>Ticket #{esc(ticket.name)}</strong> — {esc(ticket.subject)}</p>"
        f"<p>Team: {esc(ticket.agent_group)}{status_label} | Priority: {esc(ticket.priority)}</p>"
    )
    if dispatch_doc.body:
        body = dispatch_doc.body
    elif dispatch_doc.kind == "Assignment":
        body = f"<p>This ticket is assigned to you. Requester: {esc(ticket.raised_by)}</p>{ticket.description or ''}"
    elif dispatch_doc.kind == "Acknowledgement":
        body = (
            "<p>Your request has been received and shared with the assigned team.</p>"
            f"{ticket.description or ''}"
        )
    elif dispatch_doc.kind == "Reply":
        comm = frappe.get_doc("Communication", dispatch_doc.communication)
        body = f"<p><strong>From:</strong> {esc(comm.sender)}</p>{comm.content or ''}"
    elif dispatch_doc.kind == "Status":
        body = f"<p>Ticket status is now <strong>{esc(ticket.status)}</strong>.</p>"
    else:
        body = "<p>There is an update on this ticket.</p>"
    actions = (
        "<hr><p><strong>Ticket actions:</strong> The assigned agent can reply "
        "<code>#resolved</code> when the work is complete. The requester can "
        "reply <code>#close</code> to close the ticket.</p>"
    )
    return header + "<hr>" + body + actions


def attachments(dispatch_doc, ticket):
    if dispatch_doc.kind not in ("Assignment", "Reply"):
        return []
    filters = {"attached_to_doctype": "HD Ticket", "attached_to_name": ticket.name}
    if dispatch_doc.kind == "Reply" and dispatch_doc.communication:
        filters = {"attached_to_doctype": "Communication", "attached_to_name": dispatch_doc.communication}
    urls = frappe.get_all("File", filters=filters, pluck="file_url")
    if dispatch_doc.kind == "Assignment":
        first = frappe.db.get_value("Communication", {"reference_doctype": "HD Ticket", "reference_name": ticket.name, "sent_or_received": "Received"}, "name", order_by="creation asc")
        if first:
            urls += frappe.get_all("File", filters={"attached_to_doctype": "Communication", "attached_to_name": first}, pluck="file_url")
    return [dict(file_url=url) for url in dict.fromkeys(urls)]


def flush_dispatches():
    try:
        flush_dispatches_locked()
    except LockError:
        # Another worker already owns the dispatch batch.
        return


def flush_dispatches_locked():
    if not enabled():
        return
    with frappe.cache.lock("oneture-email-dispatch", timeout=180, blocking=False):
        frappe.db.commit()
        rows = frappe.get_all("Oneture Email Dispatch", filters={"state": ["in", ["Pending", "Error"]]}, fields=["name", "next_attempt"], order_by="creation asc", limit=100)
        for row in rows:
            if row.next_attempt and row.next_attempt > now_datetime():
                continue
            try:
                frappe.db.savepoint("dispatch")
                try:
                    doc = frappe.get_doc("Oneture Email Dispatch", row.name, for_update=True)
                except frappe.DoesNotExistError:
                    # The ticket was deleted after this batch selected its rows.
                    continue
                if doc.state not in ("Pending", "Error"):
                    continue
                if not frappe.db.exists("HD Ticket", doc.ticket):
                    doc.db_set("state", "Skipped", update_modified=False)
                    frappe.db.commit()
                    continue
                ticket = frappe.get_doc("HD Ticket", doc.ticket)
                if doc.kind == "Assignment" and (doc.recipient not in assigned_users(ticket) or redundant_parent_assignment(ticket, doc.recipient)):
                    doc.db_set("state", "Skipped", update_modified=False)
                    frappe.db.commit()
                    continue
                account = frappe.get_doc("Email Account", settings().support_account)
                queue = frappe.sendmail(
                    recipients=[doc.recipient], sender=account.email_id,
                    cc=email_list(doc.cc),
                    subject=doc.subject, message=render(doc, ticket),
                    reference_doctype="HD Ticket", reference_name=ticket.name,
                    communication=doc.communication,
                    reply_to=account.email_id, attachments=attachments(doc, ticket),
                    email_headers={"X-Auto-Generated": "oneture-helpdesk", "Auto-Submitted": "auto-generated"},
                    now=False,
                )
                doc.db_set(dict(state="Queued", email_queue=queue.name if queue else None, attempts=doc.attempts + 1, error=None, next_attempt=None), update_modified=False)
                frappe.db.commit()
            except Exception:
                error = frappe.get_traceback()
                frappe.db.rollback(save_point="dispatch")
                attempts = (frappe.db.get_value("Oneture Email Dispatch", row.name, "attempts") or 0) + 1
                frappe.db.set_value("Oneture Email Dispatch", row.name, dict(state="Error", attempts=attempts, error=error, next_attempt=add_to_date(now_datetime(), minutes=min(60, 2 ** min(attempts, 6)))), update_modified=False)
                frappe.db.commit()
                frappe.log_error(title="Oneture email notification could not be queued", message=error)


def sla_warnings():
    if not enabled():
        return
    now = now_datetime()
    end = add_to_date(now, hours=settings().sla_warning_hours or 4)
    for row in frappe.get_all("HD Ticket", filters={"status_category": ["!=", "Resolved"], "resolution_by": ["between", [now, end]]}, pluck="name"):
        ticket = frappe.get_doc("HD Ticket", row)
        for recipient in assigned_users(ticket) or team_users(ticket.agent_group):
            dispatch(ticket, recipient, "SLA", f"sla:{ticket.name}:{ticket.resolution_by}", body=f"<p>Resolution deadline approaching: {escape_html(str(ticket.resolution_by))}</p>")
