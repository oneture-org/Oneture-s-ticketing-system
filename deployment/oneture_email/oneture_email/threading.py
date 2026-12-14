"""Keep each ticket's outgoing mail in one shared email conversation."""
import re
from email import policy
from email.parser import HeaderParser

import frappe


def message_ids(value):
    """Normalize stored IDs and reject header control characters."""
    if not value or "\r" in value or "\n" in value:
        return []
    values = re.findall(r"<([^<>\s]+)>", value) or [value.strip("<> \t")]
    return [f"<{item}>" for item in values if re.fullmatch(r"[^<>\s]+@[^<>\s]+", item)]


def rewrite_headers(raw, parent=None, references=(), subject=None):
    """Change only the top-level headers; keep encoded body/attachments intact."""
    match = re.search(r"\r?\n\r?\n", raw)
    if not match:
        raise ValueError("Queued email has no MIME header/body separator")
    headers = HeaderParser(policy=policy.SMTP).parsestr(raw[:match.start()])
    for key in ("In-Reply-To", "References", "X-In-Reply-To", "X-References"):
        if key in headers:
            del headers[key]
    if parent:
        headers["In-Reply-To"] = parent
        headers["References"] = " ".join(references)
    if subject is not None:
        if "Subject" in headers:
            del headers["Subject"]
        headers["Subject"] = subject
    return headers.as_string().rstrip("\r\n") + match.group() + raw[match.end():]


def prepare_thread(doc, method=None):
    if doc.reference_doctype != "HD Ticket" or not doc.reference_name:
        return
    headers = HeaderParser(policy=policy.default).parsestr(doc.message or "", headersonly=True)
    if headers.get("X-Auto-Generated") != "oneture-helpdesk":
        return
    # Serialize notifications for a ticket even when different workers enqueue them.
    frappe.db.get_value("HD Ticket", doc.reference_name, "name", for_update=True)
    outgoing = frappe.db.sql("""
        SELECT q.name, q.message_id, q.message, q.creation
        FROM `tabEmail Queue` q
        WHERE q.reference_doctype = 'HD Ticket' AND q.reference_name = %s
          AND q.status IN ('Not Sent', 'Sending', 'Sent', 'Partially Sent')
          AND q.message_id IS NOT NULL
        ORDER BY q.creation DESC, q.name DESC LIMIT 1
    """, (doc.reference_name,), as_dict=True)
    incoming = frappe.get_all(
        "Communication",
        filters={"reference_doctype": "HD Ticket", "reference_name": doc.reference_name,
                 "sent_or_received": "Received", "custom_email_authenticated": 1},
        fields=["message_id", "subject", "creation"],
        order_by="creation desc", limit=1,
    )
    previous = outgoing[0] if outgoing else None
    received = incoming[0] if incoming else None
    refs = []
    subject = None
    if previous:
        previous_headers = HeaderParser(policy=policy.default).parsestr(previous.message or "", headersonly=True)
        # HeaderParser unfolds folded headers before validation.
        refs.extend(message_ids(" ".join(str(previous_headers.get("References", "")).splitlines())))
        refs.extend(message_ids(previous.message_id))
        subject = str(previous_headers.get("Subject") or headers.get("Subject") or "")
    parent_ids = message_ids(previous.message_id) if previous else []
    if received and (not previous or received.creation > previous.creation):
        parent_ids = message_ids(received.message_id) or parent_ids
        if not subject:
            subject = received.subject or str(headers.get("Subject") or "")
    if parent_ids:
        parent = parent_ids[-1]
        refs = list(dict.fromkeys([*refs, parent]))
        # Keep the root and recent ancestry without growing headers indefinitely.
        if len(refs) > 20:
            refs = [refs[0], *refs[-19:]]
        doc.message = rewrite_headers(doc.message, parent, refs, subject)
    else:
        doc.message = rewrite_headers(doc.message, subject=subject)
