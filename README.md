# Oneture Helpdesk

Oneture Helpdesk is an email-first ticketing system for internal requests.
Employees email the support mailbox, follow the ticket conversation by email,
and receive updates as the ticket moves through its lifecycle.

## Email workflow

- Send a request to the support mailbox and CC the agent who should own it.
- The system assigns the ticket to that active agent and uses their team.
- Incoming mail is checked every **2 minutes**.
- Notification dispatch and outgoing email delivery run every **1 minute**.
- Replies stay in the ticket conversation. A reply from the requester reopens a
  resolved ticket.

## Ticket commands

Put one command at the start of a new reply.

| Command | Effect |
| --- | --- |
| `#resolved` | The assigned team or a manager marks the ticket Resolved. |
| `#close` | The requester or a manager closes the ticket. |
| `#reopen` | Reopens a resolved ticket. A closed ticket remains closed. |
| `#assign agent@oneture.com` | Assigns the ticket to an agent on its current team. |
| `#team DevOps` | Moves the ticket to an enabled team. |

The support mailbox must authenticate the sender before applying commands.

## Employee onboarding and offboarding

HR can start an onboarding or offboarding request by email. The system creates
linked department tasks based on configured rules. For example, it skips the
laptop task when no laptop is required. The parent ticket resolves after its
department tasks finish, then the requester can close it.

## Recent Oneture changes

- Replaced default product identity with Oneture name and artwork.
- Added email based assignment using the intended assignee in CC.
- Kept requester, assignee, and team replies connected to the ticket conversation.
- Added ticket commands and final closed ticket behavior.
- Added configurable onboarding, offboarding, and SLA notifications.
- Reduced inbox polling to two minutes and outgoing email jobs to one minute.
- Fixed invite acceptance so new agents can activate their accounts.
- Added Jenkins image deployment with health checks and recovery before migration.

## Configuration

Configure the support mailbox under **Email Account**. Manage routing, teams,
workflow tasks, and SLA notifications in **Oneture Email Settings**.

See [Oneture Email configuration](deployment/oneture_email/README.md) for
operational details and [deployment notes](deployment/DEPLOYED-SOURCE.md) for
build and release procedures.
