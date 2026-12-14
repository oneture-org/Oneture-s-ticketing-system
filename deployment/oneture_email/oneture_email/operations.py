"""Operator-only utilities, invoked through bench; no exposed HTTP endpoints."""
import imaplib
import smtplib
import ssl
from email import message_from_bytes
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

import frappe

from oneture_email.config import support_account_name


def mailbox_check(account_name=None):
    account = frappe.get_doc("Email Account", support_account_name(account_name))
    password = account.get_password("password")
    with imaplib.IMAP4_SSL(account.email_server, int(account.incoming_port or 993), timeout=25) as client:
        client.login(account.login_id or account.email_id, password)
        result, _ = client.select("INBOX", readonly=True)
    with smtplib.SMTP(account.smtp_server, int(account.smtp_port or 587), timeout=25) as client:
        client.starttls(context=ssl.create_default_context())
        client.login(account.login_id or account.email_id, password)
    return dict(account=account.name, email=account.email_id, imap=result, smtp="authenticated")


def send_probe(account_name, recipient, subject, body, reply_to_message_id=None, attachment=False):
    account = frappe.get_doc("Email Account", account_name)
    allowed = set(frappe.get_all("HD Agent", pluck="user")) | set(frappe.get_all("Email Account", pluck="email_id"))
    if recipient not in allowed:
        frappe.throw("Verification emails are restricted to configured test users and mailboxes.")
    message = EmailMessage()
    message["From"] = account.email_id
    message["To"] = recipient
    message["Subject"] = subject
    message["Message-ID"] = make_msgid(domain="oneture-helpdesk-verification.local")
    message["Date"] = formatdate(localtime=True)
    if reply_to_message_id:
        value = "<" + reply_to_message_id.strip("<>") + ">"
        message["In-Reply-To"] = value
        message["References"] = value
    message.set_content(body)
    if attachment:
        message.add_attachment(b"Oneture email workflow verification attachment.\n", maintype="text", subtype="plain", filename="workflow-verification.txt")
    with smtplib.SMTP(account.smtp_server, int(account.smtp_port or 587), timeout=25) as client:
        client.starttls(context=ssl.create_default_context())
        client.login(account.login_id or account.email_id, account.get_password("password"))
        client.send_message(message)
    return dict(message_id=message["Message-ID"], sender=account.email_id, recipient=recipient, subject=subject)


def read_probe(account_name, subject_token):
    account = frappe.get_doc("Email Account", account_name)
    found = []
    with imaplib.IMAP4_SSL(account.email_server, int(account.incoming_port or 993), timeout=25) as client:
        client.login(account.login_id or account.email_id, account.get_password("password"))
        client.select("INBOX", readonly=True)
        _, ids = client.search(None, "SUBJECT", '"' + subject_token.replace('"', '') + '"')
        for number in ids[0].split()[-12:]:
            _, payload = client.fetch(number, "(BODY.PEEK[])")
            raw = next(part[1] for part in payload if isinstance(part, tuple))
            msg = message_from_bytes(raw)
            found.append(dict(subject=msg.get("Subject"), sender=msg.get("From"), message_id=msg.get("Message-ID"), in_reply_to=msg.get("In-Reply-To"), generated=msg.get("X-Auto-Generated"), authentication=msg.get_all("Authentication-Results"), received=msg.get_all("Received")))
    return found


def intake_diagnostics(account_name=None):
    from oneture_email.config import enabled
    from frappe.email.doctype.email_account.email_account import get_max_email_uid

    account = frappe.get_doc("Email Account", support_account_name(account_name))
    mails = account.get_inbound_mails()
    return dict(enabled=enabled(), controller=str(type(account)), next_uid=get_max_email_uid(account.name), rule=account.build_email_sync_rule(), fetched=[dict(subject=mail.subject, uid=mail.uid, controller=str(type(mail))) for mail in mails])


def process_probe(subject_token, account_name=None):
    """Process an actual delivered verification email while a legacy inbox backlog drains."""
    from oneture_email.mail import EmailInboundMail
    from frappe.email.receive import SentEmailInInboxError

    if not subject_token.startswith("EMAIL-VERIFY-"):
        frappe.throw("Only explicitly tagged verification messages can be selected.")
    account = frappe.get_doc("Email Account", support_account_name(account_name))
    messages = []
    with imaplib.IMAP4_SSL(account.email_server, int(account.incoming_port or 993), timeout=25) as client:
        client.login(account.email_id, account.get_password("password"))
        client.select("INBOX", readonly=True)
        _, ids = client.uid("search", None, "SUBJECT", '"' + subject_token.replace('"', '') + '"')
        for uid in ids[0].split():
            _, payload = client.uid("fetch", uid, "(BODY.PEEK[])")
            raw = next(part[1] for part in payload if isinstance(part, tuple))
            parsed = message_from_bytes(raw)
            if parsed.get("X-Auto-Generated") or parsed.get("Auto-Submitted"):
                continue
            messages.append((uid.decode(), raw))
    results = []
    for uid, raw in messages:
        try:
            comm = EmailInboundMail(raw, account, uid=uid, append_to="HD Ticket").process()
        except SentEmailInInboxError:
            continue
        results.append(dict(communication=comm.name, ticket=comm.reference_name, sender=comm.sender, authenticated=comm.custom_email_authenticated))
    frappe.db.commit()
    return results


def repair_existing():
    from oneture_email.config import address, team_users

    repaired = []
    for name in frappe.get_all("HD Ticket", pluck="name"):
        ticket = frappe.get_doc("HD Ticket", name)
        agents = set(team_users(ticket.agent_group))
        comms = frappe.get_all("Communication", filters={"reference_doctype": "HD Ticket", "reference_name": name}, fields=["sender", "sent_or_received", "creation", "content"], order_by="creation asc")
        replies = [c for c in comms if c.sent_or_received == "Sent" or (address(c.sender) in agents and address(c.sender) != address(ticket.raised_by))]
        if replies:
            ticket.first_responded_on = ticket.first_responded_on or replies[0].creation
            ticket.last_agent_response = ticket.last_agent_response or replies[-1].creation
        if ticket.status in ("Closed", "Resolved") and not ticket.resolution_date:
            commands = [c for c in comms if ("#resolved" in (c.content or "").lower() and address(c.sender) in agents) or ("#close" in (c.content or "").lower() and address(c.sender) == address(ticket.raised_by))]
            ticket.resolution_date = commands[-1].creation if commands else ticket.modified
        ticket.custom_email_initialized = 1
        ticket.flags.email_event = "repair"
        ticket.save(ignore_permissions=True)
        repaired.append(dict(name=name, status=ticket.status, category=ticket.status_category, agreement_status=ticket.agreement_status))
    frappe.db.commit()
    return repaired


def retire_superseded_dispatches():
    """Expire only our unsent duplicate queue rows; preserve the authoritative dispatch."""
    retired = []
    authoritative = set(frappe.get_all("Oneture Email Dispatch", filters={"email_queue": ["is", "set"]}, pluck="email_queue"))
    for name in frappe.get_all("Email Queue", filters={"status": "Not Sent", "message": ["like", "%X-Auto-Generated: oneture-helpdesk%"]}, pluck="name"):
        if name in authoritative:
            continue
        queue = frappe.get_doc("Email Queue", name, for_update=True)
        if queue.status == "Not Sent":
            queue.db_set("status", "Expired", update_modified=False)
            retired.append(name)
    frappe.db.commit()
    return retired
