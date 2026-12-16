import hashlib
import re

import frappe
from redis.exceptions import LockError
from frappe.core.doctype.communication.communication import Communication
from frappe.utils.html_utils import sanitize_html
from helpdesk.overrides.email_account import CustomEmailAccount, CustomInboundMail
from frappe.email.doctype.email_account.email_account import get_max_email_uid

from oneture_email.config import address, clean_reply, enabled, populate_fields, route, settings


class EmailAccount(CustomEmailAccount):
    def receive(self):
        if not enabled() or self.name != settings().support_account:
            return super().receive()
        try:
            self.receive_email_batch()
        except LockError:
            return

    def receive_email_batch(self):
        with frappe.cache.lock("oneture-mailbox:" + self.name, timeout=600, blocking=False):
            super().receive()
            end = getattr(self, "_email_batch_end", None)
            if end:
                self.db_set("custom_email_last_uid", max(self.custom_email_last_uid or 0, end), update_modified=False)
                frappe.db.commit()

    def build_email_sync_rule(self):
        if enabled() and self.name == settings().support_account and self.use_imap:
            start = max(get_max_email_uid(self.name), (getattr(self, "custom_email_last_uid", 0) or 0) + 1)
            return f"UID {start}:*"
        return super().build_email_sync_rule()

    def get_incoming_server(self, in_receive=False, email_sync_rule="UNSEEN"):
        server = super().get_incoming_server(in_receive=in_receive, email_sync_rule=email_sync_rule)
        if in_receive and server and enabled() and self.name == settings().support_account:
            original = server.get_messages

            def get_messages(*args, **kwargs):
                result = original(*args, **kwargs)
                count = len(result.get("latest_messages", []))
                uids = result.get("uid_list", [])[:count]
                if uids:
                    self._email_batch_end = max(int(uid) for uid in uids)
                return result

            server.get_messages = get_messages
        return server

    def get_inbound_mails(self):
        mails = super().get_inbound_mails()
        if enabled() and self.name == settings().support_account:
            cutoff = getattr(settings(), "intake_from", None)
            if cutoff:
                mails = [mail for mail in mails if frappe.utils.get_datetime(mail.date) >= frappe.utils.get_datetime(cutoff)]
            for mail in mails:
                mail.__class__ = EmailInboundMail
        return mails


class EmailInboundMail(CustomInboundMail):
    def process(self):
        message_id = (self.message_id or "").strip()
        lock_key = "oneture-email:" + hashlib.sha256((message_id or str(self.raw_message)).encode()).hexdigest()
        with frappe.cache.lock(lock_key, timeout=180, blocking_timeout=30):
            frappe.db.commit()
            result = super().process()
            if result and self.flags.get("is_new_communication") and result.reference_doctype == "HD Ticket" and result.custom_email_actor == "Requester" and result.custom_email_authenticated:
                from oneture_email.workflows import create_departmental_tasks
                create_departmental_tasks(frappe.get_doc("HD Ticket", result.reference_name))
            # The native receiver commits after process returns; hold the duplicate guard
            # until the message and all its effects have become visible to other pulls.
            frappe.db.commit()
            return result

    def _build_communication_doc(self):
        append_to = self.append_to if self.email_account.use_imap else self.email_account.append_to
        if append_to == "HD Ticket" and not self.reference_document():
            if not self.is_organization_sender():
                # The mailbox cursor still advances. Store no ticket or communication.
                return None
        return super()._build_communication_doc()

    def is_organization_sender(self):
        domain = (frappe.conf.get("oneture_ticket_sender_domain") or "oneture.com").strip().lower()
        if address(self.from_email).rpartition("@")[2] != domain:
            return False
        # Use Google's first authentication result and require the DMARC verdict
        # and matching From domain in the same result entry.
        for header in self.mail.get_all("Authentication-Results", []):
            server, _, results = str(header).partition(";")
            if server.strip().lower() != "mx.google.com":
                continue
            return any(
                re.match(r"\s*dmarc=pass\b", result, re.I)
                and re.search(r"\bheader\.from=" + re.escape(domain) + r"(?:\s|$)", result, re.I)
                for result in results.split(";")
            )
        return False

    def reference_document(self):
        result = super().reference_document()
        if result:
            return result
        match = re.search(r"\[#([^\]\s]+)\]", self.subject or "")
        if match and frappe.db.exists("HD Ticket", match[1]):
            self._reference_document = frappe.get_doc("HD Ticket", match[1])
            return self._reference_document
        return result

    def _create_reference_document(self, doctype):
        if doctype != "HD Ticket":
            return super()._create_reference_document(doctype)
        ticket = frappe.get_doc(dict(
            doctype="HD Ticket", subject=(self.subject or "Email request")[:140],
            raised_by=self.from_email, email_account=self.email_account.name,
            description=sanitize_html(clean_reply(self.get_content() or self.content)),
            custom_email_initialized=0,
        ))
        ticket.flags.email_intake = True
        populate_fields(ticket, ticket.description)
        route(ticket, ", ".join([self.mail.get("To") or "", self.mail.get("CC") or ""]), cc=self.mail.get("CC") or "")
        ticket.insert(ignore_permissions=True)
        return ticket.name

    def as_dict(self):
        data = super().as_dict()
        sender_domain = address(self.from_email).rpartition("@")[2]
        trusted_results = [value for value in self.mail.get_all("Authentication-Results", []) if re.match(r"\s*mx\.google\.com\s*;", value, re.I)]
        authenticated = any(
            re.search(r"\bdmarc=pass\b", value, re.I)
            and re.search(r"header\.from=" + re.escape(sender_domain) + r"(?:[;\s]|$)", value, re.I)
            for value in trusted_results
        )
        if not authenticated and address(self.from_email) == address(self.email_account.email_id) and not self.mail.get_all("Authentication-Results"):
            received = self.mail.get_all("Received", [])
            authenticated = bool(received and re.search(r"\bby\s+smtp\.gmail\.com\s+with\s+ESMTPSA\b", received[0], re.I))
            if not authenticated and self.is_reply_to_system_sent_mail():
                parent = self.parent_email_queue()
                ticket_id = re.search(r"\[#([^\]\s]+)\]", self.subject or "")
                authenticated = bool(
                    parent
                    and parent.reference_doctype == "HD Ticket"
                    and parent.reference_name
                    and ticket_id
                    and parent.reference_name == ticket_id[1]
                    and frappe.db.exists("HD Ticket", parent.reference_name)
                )
        data["custom_email_authenticated"] = int(authenticated)
        return data


class EmailCommunication(Communication):
    def before_validate(self):
        self.prepare_email_content()

    def on_update(self):
        super().on_update()
        self.sync_initial_description()

    def sync_initial_description(self):
        if not enabled() or self.reference_doctype != "HD Ticket" or self.sent_or_received != "Received" or not self.custom_email_processed:
            return
        first = frappe.db.get_value("Communication", {"reference_doctype": "HD Ticket", "reference_name": self.reference_name, "sent_or_received": "Received"}, "name", order_by="creation asc")
        if first == self.name:
            frappe.db.set_value("HD Ticket", self.reference_name, "description", self.content, update_modified=False)

    def prepare_email_content(self):
        if not enabled() or self.reference_doctype != "HD Ticket" or self.sent_or_received != "Received":
            return
        if not self.custom_email_original_content:
            self.custom_email_original_content = self.content
        if self.message_id and self.email_account:
            self.custom_email_message_key = hashlib.sha256((self.email_account + ":" + self.message_id.strip()).encode()).hexdigest()
        self.content = sanitize_html(clean_reply(self.content))

    def send_email(self, *args, **kwargs):
        if enabled() and self.reference_doctype == "HD Ticket" and kwargs.get("is_inbound_mail_communcation"):
            return
        return super().send_email(*args, **kwargs)
