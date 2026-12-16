import re

import frappe
from frappe.desk.form import assign_to
from frappe.utils import escape_html, now_datetime
from frappe.utils.html_utils import sanitize_html
from helpdesk.consts import SERVER_COMPUTED_FIELDS
from helpdesk.helpdesk.doctype.hd_ticket.hd_ticket import HDTicket

from oneture_email.config import address, addresses, assigned_users, enabled, is_manager, populate_fields, route, settings, team_users, text_content
from oneture_email.notifications import dispatch


EMAIL_COMMAND = re.compile(r"(?im)^\s*#(resolved|close|reopen|assign|team)\b(?:[ \t]+([^\n]*))?")


class EmailTicket(HDTicket):
    def before_validate(self):
        self.enforce_closed_state()
        self.prepare_email_defaults()
        super().before_validate()
        self.validate_email_policy()

    def before_save(self):
        self.enforce_closed_state()
        super().before_save()

    def enforce_closed_state(self):
        previous = self.get_doc_before_save()
        if previous and previous.status == "Closed" and self.status != "Closed":
            frappe.throw("Closed tickets are final. Raise a new request instead.")

    def after_insert(self):
        self.run_native_after_insert()
        self.assign_preferred_agent()

    def on_update(self):
        super().on_update()
        self.notify_status_change()
        self.schedule_parent_update()

    def prepare_email_defaults(self):
        if not enabled():
            return
        self.custom_workflow_key = self.custom_workflow_key or None
        if self.is_new():
            if self.description:
                populate_fields(self, self.description)
            if not self.via_customer_portal:
                route(self)
            self.priority = self.priority or settings().default_priority
        # Native set_status_category preserves a populated category. Recompute it
        # before native response, resolution, and SLA calculations run.
        self.status_category = frappe.db.get_value("HD Ticket Status", self.status or "Open", "category")

    def validate_email_policy(self):
        if not enabled():
            return
        if self.custom_leave_start_date and self.custom_leave_end_date and str(self.custom_leave_end_date) < str(self.custom_leave_start_date):
            frappe.throw("Leave End Date cannot be before Leave Start Date.")
        previous = self.get_doc_before_save()
        if not previous or previous.status == self.status:
            return
        if self.status == "Closed" and not self.flags.get("email_authorized_close"):
            if address(frappe.session.user) != address(self.raised_by) and not is_manager(frappe.session.user):
                frappe.throw("Only the requester or a manager can close a ticket. Agents should resolve it.")
        if self.custom_workflow_kind and not self.ticket_split_from and self.status in ("Closed", "Resolved"):
            pending = frappe.get_all("HD Ticket", filters={"ticket_split_from": self.name, "status_category": ["!=", "Resolved"]}, pluck="name")
            if pending:
                frappe.throw("Departmental tasks are still pending: " + ", ".join(pending))

    def run_native_after_insert(self):
        if not enabled() or not (self.flags.get("email_intake") or self.flags.get("workflow_child")):
            super().after_insert()
            return
        description = self.description
        self.description = None
        try:
            super().after_insert()
        finally:
            self.description = description

    def assign_preferred_agent(self):
        if not enabled() or not self.custom_preferred_agent:
            return
        if self.custom_preferred_agent not in team_users(self.agent_group):
            frappe.throw("Preferred agent must belong to the ticket team.")
        if set(assigned_users(self)) == {self.custom_preferred_agent}:
            return
        assign_to.clear("HD Ticket", self.name, ignore_permissions=True)
        assign_to._add(dict(doctype="HD Ticket", name=self.name, assign_to=[self.custom_preferred_agent], description=self.subject), ignore_permissions=True)

    def on_communication_update(self, communication):
        if not enabled() or communication.sent_or_received != "Received":
            return super().on_communication_update(communication)
        self.process_incoming_message(communication)

    def process_incoming_message(self, communication):
        if self.is_merged and self.merged_with and self.redirect_communication_to_merge_target(communication):
            return
        frappe.db.get_value("HD Ticket", self.name, "name", for_update=True)
        if frappe.db.get_value("Communication", communication.name, "custom_email_processed"):
            return
        self.flags.for_update = True
        self.reload()
        self.flags.for_update = False
        self.flags.email_event = communication.name
        self.flags.ignore_customer_edit_guard = True
        self.flags.ignore_permlevel_for_fields = list(SERVER_COMPUTED_FIELDS)
        first = not self.custom_email_initialized
        sender = address(communication.sender)
        requester = address(self.raised_by)
        agents = set(team_users(self.agent_group) + assigned_users(self))
        is_agent = sender in agents or (frappe.db.exists("User", sender) and is_manager(sender))
        body = text_content(communication.content)
        commands = EMAIL_COMMAND.findall(body)
        actor = "Requester" if sender == requester else "Agent" if is_agent else "Other"
        # One person can submit an HR workflow and also be its only HR assignee.
        # Let explicit commands select that person's authorized role; ordinary
        # replies still count as requester replies.
        if len(commands) == 1 and is_agent:
            verb = commands[0][0].lower()
            if verb in ("resolved", "assign", "team"):
                actor = "Agent"
            elif verb == "close" and sender == requester:
                actor = "Requester"
        if actor == "Agent" and communication.flags.get("in_receive") and not communication.custom_email_authenticated:
            actor = "Other"
        communication.custom_email_actor = actor
        previous_status = self.status
        rejected = None
        if actor == "Other":
            rejected = "This sender is not the requester or an authorized agent for this ticket. The message was retained for review."
        elif commands and communication.flags.get("in_receive") and not communication.custom_email_authenticated:
            rejected = "The mailbox could not authenticate the sender. The command was not applied."
        elif len(commands) > 1:
            rejected = "Use one ticket command per email."
        elif commands:
            rejected = self.apply_command(commands[0], actor, sender)
        elif not first and actor == "Requester":
            if self.status == "Resolved":
                self.status = self.ticket_reopen_status
        if (
            not rejected
            and self.status != previous_status
            and len(commands) == 1
            and commands[0][0].lower() in ("resolved", "close")
        ):
            # Save the recipients before the status update can close the assignments.
            self.flags.email_status_reply = frappe._dict(
                sender=sender,
                note=EMAIL_COMMAND.sub(
                    lambda match: match.group(2) or "", body
                ).strip(),
                assignees=assigned_users(self),
            )
        if actor == "Agent":
            self.first_responded_on = self.first_responded_on or communication.communication_date or now_datetime()
            self.last_agent_response = communication.communication_date or now_datetime()
        elif actor == "Requester":
            self.last_customer_response = communication.communication_date or now_datetime()
        if not self.description:
            self.db_set("description", sanitize_html(communication.content or ""), update_modified=False)
        self.custom_email_initialized = 1
        try:
            self.save(ignore_permissions=True)
        finally:
            self.flags.pop("email_status_reply", None)
        communication.db_set(dict(custom_email_processed=1, custom_email_actor=actor), update_modified=False)
        self.send_incoming_notifications(communication, actor, first, rejected)
        self.flags.email_event = None

    def apply_command(self, command, actor, sender):
        verb, argument = command
        verb = verb.lower()
        if self.status == "Closed" and verb in ("resolved", "reopen"):
            return "Closed tickets are final. Raise a new request instead."
        if verb == "close":
            if actor != "Requester" and not is_manager(sender):
                return "Only the requester or a manager can close this ticket. Use #resolved instead."
            pending = frappe.get_all("HD Ticket", filters={"ticket_split_from": self.name, "status_category": ["!=", "Resolved"]}, pluck="name")
            if pending:
                return "Departmental tasks are still pending: " + ", ".join(pending)
            self.flags.email_authorized_close = True
            self.status = "Closed"
        elif verb == "resolved":
            if actor != "Agent":
                return "Only the assigned team or a manager can resolve this ticket."
            pending = frappe.get_all("HD Ticket", filters={"ticket_split_from": self.name, "status_category": ["!=", "Resolved"]}, pluck="name")
            if pending:
                return "Departmental tasks are still pending: " + ", ".join(pending)
            self.status = "Resolved"
        elif verb == "reopen":
            self.status = self.ticket_reopen_status
        elif verb in ("assign", "team"):
            if actor != "Agent":
                return "Only the ticket team or a manager can reassign this ticket."
            target = argument.strip().split()[0] if argument.strip() else ""
            if verb == "assign":
                target = address(target)
                if not frappe.db.exists("HD Agent", target):
                    return "Use #assign followed by an existing agent email address."
                if target not in team_users(self.agent_group):
                    return "The selected agent must belong to the ticket team. Use #team to change the team first."
                assign_to.clear("HD Ticket", self.name, ignore_permissions=True)
                assign_to._add(dict(doctype="HD Ticket", name=self.name, assign_to=[target], description=self.subject), ignore_permissions=True)
                self.custom_preferred_agent = target
            else:
                team = frappe.db.get_value("HD Team", {"name": argument.strip(), "disabled": 0}, "name")
                if not team:
                    return "Use #team followed by an enabled team name."
                self.agent_group = team
                self.custom_preferred_agent = None
                assign_to.clear("HD Ticket", self.name, ignore_permissions=True)
        return None

    def send_incoming_notifications(self, communication, actor, first, rejected):
        event = f"incoming:{communication.name}"
        if rejected:
            self.add_comment("Info", escape_html(rejected))
            dispatch(self, communication.sender, "Rejected", event + ":rejected", communication, f"<p>{escape_html(rejected)}</p>")
        if actor == "Other":
            return
        # A successful lifecycle command is acknowledged through the Status
        # notification generated by on_update. Sending the raw command back as
        # a separate Reply would create duplicate and confusing mail.
        commands = re.findall(r"(?im)^\s*#(resolved|close|reopen|assign|team)\b(?:[ \t]+([^\n]*))?", text_content(communication.content))
        if not rejected and len(commands) == 1 and commands[0][0].lower() in ("resolved", "close", "reopen"):
            return
        if first:
            if settings().acknowledge_new_tickets:
                # One message serves as both requester acknowledgment and
                # agent notification, keeping everyone on the incoming thread.
                participants = addresses(communication.cc)
                participants.extend(assigned_users(self) or team_users(self.agent_group))
                dispatch(
                    self, self.raised_by, "Acknowledgement", event + ":ack",
                    communication, cc=participants,
                )
            return
        addressed = set(addresses(communication.recipients)) | set(addresses(communication.cc))
        if actor == "Agent":
            targets = [self.raised_by]
            cc = [agent for agent in assigned_users(self) if address(agent) != address(communication.sender)]
        else:
            targets = assigned_users(self) or team_users(self.agent_group)
            cc = []
        targets = [recipient for recipient in targets if address(recipient) != address(communication.sender) and address(recipient) not in addressed]
        if targets:
            dispatch(
                self, targets[0], "Reply", event + ":reply", communication,
                cc=[*targets[1:], *cc],
            )

    def notify_status_change(self):
        if not enabled() or self.is_new():
            return
        previous = self.get_doc_before_save()
        if previous and previous.status != self.status:
            actor = address(frappe.session.user)
            reply = self.flags.get("email_status_reply")
            body = None
            if reply is not None:
                actor = reply.sender
                assignees = reply.assignees
                if reply.note:
                    note = escape_html(reply.note).replace("\n", "<br>")
                    body = (
                        f"<p>Ticket status is now <strong>{escape_html(self.status)}</strong>.</p>"
                        f"<p><strong>Note from {escape_html(actor)}:</strong><br>{note}</p>"
                    )
            else:
                assignees = assigned_users(self)
            if reply is None and self.flags.get("email_event"):
                actor = address(frappe.db.get_value("Communication", self.flags.email_event, "sender")) or actor
            dispatch(
                self, self.raised_by, "Status", f"status:{self.name}:{self.modified}",
                body=body,
                cc=[agent for agent in assignees if address(agent) != actor],
            )

    def schedule_parent_update(self):
        if not enabled() or not self.ticket_split_from:
            return
        previous = self.get_doc_before_save()
        if previous and previous.status != self.status:
            frappe.enqueue("oneture_email.workflows.update_parent", ticket_name=self.ticket_split_from, child_name=self.name, enqueue_after_commit=True)
