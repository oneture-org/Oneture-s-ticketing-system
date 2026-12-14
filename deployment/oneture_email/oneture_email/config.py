import re
from email.utils import getaddresses, parseaddr

import frappe
from bs4 import BeautifulSoup
from frappe.utils import getdate


def settings():
    return frappe.get_cached_doc("Oneture Email Settings")


def enabled():
    return bool(frappe.db.exists("DocType", "Oneture Email Settings") and settings().enabled)


def support_account_name(account_name=None):
    if not account_name and frappe.db.exists("DocType", "Oneture Email Settings"):
        account_name = settings().support_account
    if not account_name:
        account_name = frappe.db.get_value("Email Account", {"enable_incoming": 1, "default_incoming": 1}, "name")
    if not account_name or not frappe.db.exists("Email Account", account_name):
        frappe.throw("Select an existing support Email Account or configure the default incoming Email Account.")
    return account_name


def address(value):
    return parseaddr(value or "")[1].strip().lower()


def addresses(value):
    return list(dict.fromkeys(e.lower() for _, e in getaddresses([value or ""]) if e))


def support_addresses():
    return {email.lower() for email in frappe.get_all("Email Account", or_filters={"enable_incoming": 1, "enable_outgoing": 1}, pluck="email_id") if email}


def clean_reply(content):
    soup = BeautifulSoup(content or "", "html.parser")
    for element in list(soup.select(".gmail_quote, .yahoo_quoted, blockquote, #divRplyFwdMsg, .moz-cite-prefix")):
        if element.parent:
            if element.get("id") == "divRplyFwdMsg" or "moz-cite-prefix" in element.get("class", []):
                for sibling in list(element.next_siblings):
                    sibling.extract()
            element.decompose()
    return str(soup).strip()


def text_content(content):
    soup = BeautifulSoup(content or "", "html.parser")
    for element in soup.find_all(["br", "p", "div", "tr", "li"]):
        element.insert_after("\n")
    text = soup.get_text(" ")
    lines = []
    for line in text.splitlines():
        line = line.strip()
        if re.match(r"^(On .+wrote:|From:\s|-----Original Message-----|>).*", line, re.I):
            break
        lines.append(line)
    return "\n".join(lines).strip()


def field_pairs(content):
    pairs = {}
    soup = BeautifulSoup(content or "", "html.parser")
    for row in soup.find_all("tr"):
        cells = row.find_all(["td", "th"], recursive=False)
        if len(cells) >= 2:
            pairs[cells[0].get_text(" ", strip=True).rstrip(":").lower()] = cells[1].get_text(" ", strip=True)
    for line in text_content(content).splitlines():
        match = re.match(r"^\s*[-*• ]*([^:=]{1,65})\s*[:=]\s*(.+)$", line)
        if match:
            pairs.setdefault(" ".join(match[1].lower().split()), match[2].strip())
    return pairs


ALIASES = {
    "ticket type": "ticket_type", "type": "ticket_type", "category": "ticket_type",
    "employee code": "custom_employee_code", "emp code": "custom_employee_code", "emp id": "custom_employee_code", "keka id": "custom_employee_code",
    "full name": "custom_full_name", "employee name": "custom_full_name", "candidate name": "custom_full_name",
    "joining date": "custom_joining_date", "doj": "custom_joining_date",
    "department": "custom_department_name", "reporting manager": "custom_reporting_manager", "manager": "custom_reporting_manager",
    "card request type": "custom_card_request_type", "card type": "custom_card_request_type", "office location": "custom_office_location",
    "document type": "custom_document_type", "doc type": "custom_document_type", "purpose": "custom_document_purpose",
    "last working day": "custom_last_working_day", "lwd": "custom_last_working_day",
    "os preference": "custom_os_preference", "os": "custom_os_preference", "software name": "custom_software_name", "software": "custom_software_name",
    "business justification": "custom_business_justification", "justification": "custom_business_justification",
    "item requested": "custom_item_requested", "item": "custom_item_requested",
    "aws service": "custom_aws_service", "service": "custom_aws_service", "environment": "custom_aws_environment", "env": "custom_aws_environment",
    "aws region": "custom_aws_region", "region": "custom_aws_region", "github username": "custom_github_username", "github user": "custom_github_username",
    "repository name(s)": "custom_github_repo", "repository": "custom_github_repo", "repo": "custom_github_repo", "access level": "custom_github_access_level",
    "work email / user id": "custom_kiro_email", "work email": "custom_kiro_email", "project / reason": "custom_kiro_project", "project": "custom_kiro_project",
    "repository / pipeline name": "custom_pipeline_repo", "pipeline": "custom_pipeline_repo", "build / error link": "custom_build_link", "build link": "custom_build_link",
    "device / asset tag": "custom_device_tag", "asset tag": "custom_device_tag", "issue category": "custom_issue_category", "location": "custom_location",
    "target system / subnet": "custom_target_system", "subnet": "custom_target_system", "leave / attendance date(s)": "custom_leave_dates",
    "leave dates": "custom_leave_dates", "leave date": "custom_leave_dates", "query type": "custom_leave_query_type",
    "leave start date": "custom_leave_start_date", "leave end date": "custom_leave_end_date",
    "month / period": "custom_payroll_month", "month": "custom_payroll_month", "amount": "custom_reimbursement_amount",
}


def populate_fields(ticket, content):
    from dateutil.parser import parse

    for key, value in field_pairs(content).items():
        field = ALIASES.get(key)
        df = ticket.meta.get_field(field) if field else None
        if not df:
            continue
        try:
            if df.fieldtype == "Date":
                value = getdate(parse(value, dayfirst=not bool(re.match(r"^\d{4}-", value))))
            elif df.fieldtype in ("Currency", "Float"):
                value = float(re.sub(r"[^\d.-]", "", value))
            elif df.fieldtype == "Link":
                value = frappe.db.get_value(df.options, {"name": value}, "name")
                if not value:
                    continue
            elif df.fieldtype == "Select" and value not in (df.options or "").splitlines():
                continue
            ticket.set(field, value)
        except (ValueError, TypeError, OverflowError):
            ticket.add_comment("Info", f"Email field could not be parsed: {frappe.utils.escape_html(key)}") if not ticket.is_new() else None


def route(ticket, recipients="", cc=""):
    from oneture_email.workflows import workflow_kind

    cfg = settings()
    if not ticket.ticket_type:
        subject = (ticket.subject or "").lower()
        types = frappe.get_all("HD Ticket Type", filters={"disabled": 0}, pluck="name")
        ticket.ticket_type = next((t for t in sorted(types, key=len, reverse=True) if t.lower() in subject), cfg.default_ticket_type)
    if ticket.agent_group:
        return
    # For normal requests, the CC is the requester's explicit assignee choice.
    # Resolve that address to an enabled Helpdesk agent before applying ticket
    # type or mailbox routes, then derive the team from the agent membership.
    # Employee workflows keep their configured departmental routing.
    if not workflow_kind(ticket):
        mailboxes = support_addresses()
        for email in addresses(cc):
            if email in mailboxes or not frappe.db.exists("HD Agent", {"user": email, "is_active": 1}):
                continue
            if not frappe.db.get_value("User", {"name": email, "enabled": 1}, "name"):
                continue
            team = frappe.db.get_value("HD Team Member", {"user": email}, "parent")
            team_disabled = frappe.db.get_value("HD Team", team, "disabled") if team else 1
            if team and not team_disabled:
                ticket.agent_group, ticket.custom_preferred_agent = team, email
                return
    for row in cfg.routes:
        if row.ticket_type and row.ticket_type == ticket.ticket_type and not row.recipient_email:
            ticket.agent_group, ticket.custom_preferred_agent = row.team, row.preferred_agent
            return
    for row in cfg.routes:
        if row.recipient_email and row.recipient_email.lower() in addresses(recipients):
            ticket.agent_group, ticket.custom_preferred_agent = row.team, row.preferred_agent
            return
    ticket.agent_group = cfg.fallback_team


def team_users(team):
    return frappe.get_all("HD Team Member", filters={"parent": team}, pluck="user") if team else []


def assigned_users(ticket):
    return frappe.get_all("ToDo", filters={"reference_type": "HD Ticket", "reference_name": ticket.name, "status": "Open"}, pluck="allocated_to")


def is_manager(user):
    return user == "Administrator" or bool(set(frappe.get_roles(user)) & {"System Manager", "Agent Manager"})
