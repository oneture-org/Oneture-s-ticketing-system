from io import BytesIO

import frappe
from openpyxl import Workbook

from oneture_email.s3_storage import client_and_bucket


TEAMS = ("HR", "IT", "DevOps")
PAGE_SIZE = 500
REPORT_KEY = "reports/tickets.xlsx"
HEADERS = (
    "Ticket ID",
    "Subject",
    "Ticket Type",
    "Requester",
    "Assigned Agent",
    "Priority",
    "Created At",
    "Resolved At",
)
TICKET_FIELDS = [
    "name",
    "subject",
    "ticket_type",
    "raised_by",
    "priority",
    "creation",
    "resolution_date",
]


def daily_report():
    s3, bucket = client_and_bucket()
    workbook = Workbook(write_only=True)

    for team in TEAMS:
        sheet = workbook.create_sheet(team)
        sheet.append(HEADERS)
        _append_team_tickets(sheet, team)

    content = BytesIO()
    workbook.save(content)
    content.seek(0)
    s3.put_object(
        Bucket=bucket,
        Key=REPORT_KEY,
        Body=content.getvalue(),
        ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


def _append_team_tickets(sheet, team):
    start = 0
    while True:
        tickets = frappe.get_all(
            "HD Ticket",
            filters={"agent_group": team},
            fields=TICKET_FIELDS,
            order_by="creation asc, name asc",
            limit_start=start,
            limit_page_length=PAGE_SIZE,
        )
        if not tickets:
            return

        agents = _assigned_agents([ticket.name for ticket in tickets])
        for ticket in tickets:
            sheet.append(
                [
                    ticket.name,
                    ticket.subject,
                    ticket.ticket_type,
                    ticket.raised_by,
                    ", ".join(agents.get(ticket.name, [])),
                    ticket.priority,
                    ticket.creation,
                    ticket.resolution_date,
                ]
            )

        start += len(tickets)
        if len(tickets) < PAGE_SIZE:
            return


def _assigned_agents(ticket_names):
    assignments = frappe.get_all(
        "ToDo",
        filters={
            "reference_type": "HD Ticket",
            "reference_name": ["in", ticket_names],
            "status": "Open",
        },
        fields=["reference_name", "allocated_to"],
        order_by="creation asc",
        limit_page_length=0,
    )
    result = {}
    for assignment in assignments:
        agents = result.setdefault(assignment.reference_name, [])
        if assignment.allocated_to and assignment.allocated_to not in agents:
            agents.append(assignment.allocated_to)
    return result
