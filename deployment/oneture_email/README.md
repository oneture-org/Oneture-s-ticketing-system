# Oneture Email app

`oneture_email` adds email intake, sender policy, ticket commands, employee
workflows, and threaded notifications to Frappe Helpdesk. Frappe remains in
charge of mailbox transport, ticket records, the Email Queue, and SMTP delivery.

## Architecture

![Oneture Email architecture](../../docs/diagrams/oneture-email-architecture.png)

The diagram follows an email from the support mailbox through Frappe and the
Oneture hooks, then through ticket policy, workflow creation, and the outbound
dispatch and threading path.

### Request and resolution workflow

![Oneture Email request processing and ticket outcomes](../../docs/diagrams/oneture-email-workflow.png)

The diagram separates new mail, replies to an existing ticket, and HR/HROps
task fan-out. Only new-ticket mail goes through the configured sender-domain and
Gmail DMARC gate; replies are matched to their ticket before reply/command policy
is applied.

## Ownership and cadence

| Frappe owns | Oneture Email owns |
| --- | --- |
| Email Account transport, MIME parsing, Communication, HD Ticket, ToDo, SLA, Email Queue, SMTP retries | Email identity and authorization, email routing, commands, HR workflows, idempotent dispatch records, reply headers |

| Job | Schedule | Owner |
| --- | --- | --- |
| Support mailbox pull | Every 2 minutes (`*/2 * * * *`) | Native Frappe job; interval set after migration by `scheduler.py` |
| Oneture dispatch flush | Every minute and after a dispatch commit | `notifications.flush_dispatches` |
| Frappe Email Queue flush | Every minute | Native Frappe job; interval set after migration |
| SLA warning scan | Hourly | `notifications.sla_warnings` |

Keep the support Email Account enabled for inbound and outbound mail and selected
in **Oneture Email Settings**. New requests go to the support address in `To`;
CC the intended agent or department.

## Settings

Manage these values in **Oneture Email Settings** (`/app/oneture-email-settings`):

| Setting | Effect |
| --- | --- |
| `support_account`, `enabled` | Select the mailbox and turn the extension on. |
| `intake_from` | Ignore older messages during intake; existing tickets remain. |
| `fallback_team`, `default_ticket_type`, `default_priority` | Defaults after stronger routing matches fail. |
| `acknowledge_new_tickets` | Send one threaded acknowledgement to the requester and copy the team. |
| `sla_warning_hours` | Set the hourly SLA warning window. |
| `routes` | Ticket type or recipient address → team and optional preferred agent. |
| `workflow_tasks` | Workflow → team/type/subject, condition, selected fields, attachment sharing. |

Settings validation rejects empty/duplicate routes, preferred agents outside the
selected team, duplicate task keys, and conditions missing either key or value.

### Where to change behavior

| Change | Control surface | Notes |
| --- | --- | --- |
| Mail servers and credentials | Frappe **Email Account** | Credentials stay in site data, never source control. |
| Enable intake, mailbox, cutoff, defaults, acknowledgements, SLA window | **Oneture Email Settings** | System Manager UI at `/app/oneture-email-settings`. |
| Ticket type / recipient routing | **Routing rules** table | Choose team and optional preferred agent. |
| Onboarding / offboarding / absconding tasks | **Departmental workflow tasks** table | Choose team/type/subject, condition, included fields, and attachment sharing. |
| Teams, agents, ticket types, priorities | Helpdesk Desk | Routing rows reference these standard records. |
| Sender domain | Protected site config: `oneture_ticket_sender_domain` | Defaults to `oneture.com`; not a Desk field. |
| Sender trust, command roles, field-label aliases, routing precedence, workflow lifecycle, threading, and scheduler policy | `oneture_email` code + release | These behaviors are not changed by editing route/task rows. Another mail provider needs reviewed authentication code. |

## Identity, trust, and commands

| Sender | Ticket role |
| --- | --- |
| Address matches `raised_by` | Requester |
| Member of ticket team, current assignee, or manager | Agent |
| Neither requester nor authorized agent | Message stays on the ticket as rejected; an explanation is sent |

Incoming commands require `custom_email_authenticated`, even for the requester.
The trust check accepts Google's `mx.google.com` DMARC pass for the sender domain.
Narrow checks cover authenticated replies from the support mailbox. Other mail
providers need an explicit trust adapter before their commands are authorized.
An ordinary requester reply is matched by address and does not need to contain a
command.

Put at most one command at the start of a new line in the newly written reply.
Quoted history is stripped before command parsing.

| Command | Who can use it | Result |
| --- | --- | --- |
| `#resolved` | Ticket team, assignee, or manager | Resolves the ticket if no child task is pending |
| `#close` | Requester or manager | Closes the ticket if no child task is pending |
| `#reopen` | Requester or authorized agent | Reopens a Resolved ticket |
| `#assign agent@example.com` | Authorized agent | Assigns within the current team |
| `#team IT` | Authorized agent | Moves the ticket to an enabled team |

If the requester is also an agent, plain replies remain requester replies. A
single `#resolved`, `#assign`, or `#team` command selects their agent role;
`#close` remains a requester action. Closed tickets are final through email, UI,
and API saves. The `reopen_closed_tickets` settings field remains in the schema
but is not read by the controller.

## Routing and email fields

For a normal request, routing follows this order:

1. First eligible active Helpdesk agent in CC; their team becomes the ticket team.
2. Exact ticket-type route.
3. Recipient-address route.
4. Fallback team.

Onboarding, offboarding, and absconding bypass the CC-assignee shortcut and use
their departmental task rules. If no ticket type is set, the longest enabled
ticket-type name found in the subject is selected.

Keep legacy duplicate Round Robin rules and ticket-status Server Scripts disabled.
The Oneture ticket controller owns email status transitions.

`config.py` maps an allowlist of body labels to existing ticket fields, including
`Employee Code`, `Joining Date`, `Last Working Day`, and `AWS Region`. Arbitrary
email labels do not create fields. Route validation requires a type or recipient,
rejects duplicate route keys, and requires a preferred agent to belong to the
selected team.

## Departmental workflows

- Workflow kind comes from the subject or ticket type. A new authenticated
  requester message from an HR or HROps team member starts the workflow.
- Configured tasks choose a team, ticket type, subject, optional field condition,
  field keywords, and whether parent attachments are copied.
- A unique parent + workflow + task key makes child creation repeatable without
  duplicates. Each child has its own ticket and email thread.
- The parent resolves after every child reaches the Resolved status category.
  A reopened child reopens the parent; a pending child blocks parent close/resolve.
- The requester gets a workflow summary. Duplicate parent assignment email is
  suppressed for HR/HROps requesters; child assignments still notify their teams.

## Delivery and reliability

| Mechanism | Behavior to preserve |
| --- | --- |
| Mailbox intake | Mailbox lock, UID cursor, intake cutoff, per-message lock, and unique incoming identity prevent duplicate processing. Failed batches remain replayable; intentionally skipped messages still advance a successful batch cursor. |
| New ticket senders | New tickets from the support mailbox require an exact `oneture.com` From domain and a matching Google DMARC pass. The site config key `oneture_ticket_sender_domain` overrides the domain. Filtered messages create no ticket or Communication. Replies matched to existing tickets keep the existing authorization rules. |
| Communication | Original body is retained separately; stored content is sanitized and quotes are removed. The workflow runs once even if Frappe later saves attachments or message content. |
| Ticket state | Recompute `status_category` from the selected HD Ticket Status before native response, resolution, and SLA logic. Native code preserves a populated category. |
| Status replies | When an authorized `#resolved` or `#close` changes the status, the status email includes any new text from that reply and omits the command token and quoted history. The app captures the assigned recipients before saving the new status. |
| Dispatch | Unique event/recipient/CC identity prevents duplicates. Ticket and dispatch changes commit before delivery. App retries queue creation; it does not replace Frappe's SMTP retry behavior. |
| Threading | `threading.py` writes `In-Reply-To` and `References`, preserves MIME body and attachments, and sets `Reply-To` to support. Automatic relays skip addresses already on the incoming message. |
| Existing Gmail threads | New notifications continue the latest known ticket conversation. Gmail threads from before the first Oneture notification cannot be merged retroactively. |
| Queue status | `Queued` means Frappe accepted the job, not that it was delivered. Review the linked Email Queue status and errors before retrying an uncertain SMTP outcome. |
| Ticket deletion | Dispatch rows are removed in the ticket transaction. If a linked Email Queue row still exists, it must be `Sent`; sent queue history is retained. |

## Code map

| File | Responsibility |
| --- | --- |
| `oneture_email/hooks.py` | Class overrides, document events, scheduler hooks |
| `oneture_email/mail.py` | Mailbox polling, UID cursor, message lock/dedup, ticket matching, sender authentication |
| `oneture_email/config.py` | Settings, email cleanup, body-field aliases, routing |
| `oneture_email/ticket.py` | Defaults, actor role, command policy, status/response times, notification events |
| `oneture_email/workflows.py` | HR/HROps child tickets and parent status synchronization |
| `oneture_email/notifications.py` | Dispatch identity, notification types, retry, Email Queue submission, SLA warnings |
| `oneture_email/threading.py` | Outgoing reply ancestry and MIME header updates |
| `oneture_email/install.py` | Settings and dispatch DocTypes, custom fields, validation, initial setup |
| `oneture_email/scheduler.py` | Native mailbox and Email Queue schedule adjustments |
| `oneture_email/operations.py` | Restricted bench-only probes and repairs; no HTTP endpoints |

Start at `hooks.py` to see how Frappe calls the app. Keep these changes in
`oneture_email`; do not patch upstream Frappe or Helpdesk email source.

## Operator checks

| Symptom | Check first |
| --- | --- |
| New mail does not create a ticket | Email Account IMAP, `Oneture Email Settings.enabled`, `intake_from`, mailbox pull Scheduled Job Type, Frappe Error Log, and Unhandled Email. The hidden `custom_email_last_uid` is the per-account cursor. |
| Agent reply or command is rejected | Ticket team/assignee/manager membership, then trusted Gmail `Authentication-Results`. Other providers are not trusted by default. |
| Notification is missing | Open **Oneture Email Dispatch**, follow its Email Queue link, and inspect queue status/error. Do not equate `Queued` with `Sent`. |
| Duplicate or uncertain delivery | Compare dispatch identity with the linked queue row. Review `Sending`/uncertain SMTP results before manual retry. |
| Thread is broken | Inspect newest generated queue message's `Message-ID`, `In-Reply-To`, and `References`; existing Gmail conversations cannot be retrofitted. |
| Hooks disappear after image rebuild | Recreate `configurator` with `compose up` (not `compose start`); check `sites/apps.txt` and that the Email Account controller is `oneture_email.mail.EmailAccount`. |

## Build, deploy, and rollback

- The normal Jenkins path builds the full v16 image with the root
  [`Dockerfile.deployed`](../../Dockerfile.deployed). Keep backend, frontend,
  WebSocket, workers, scheduler, and configurator on that same image.
- `deployment/oneture_email/Dockerfile` plus `deploy.py` / `refresh.py` are a
  manual extension-only path. They modify Compose differently; do not mix them
  with a Jenkins-managed release without reviewing active image references.
- The Jenkins deploy script can restore the previous release before migration.
  Once `bench migrate` starts, rollback is manual; reverting an image does not
  undo database migrations. Back up messages received since deployment before
  any database restore.
- Keep mailbox credentials and site data outside source control. See the
  [deployment guide](../../DEPLOYED-SOURCE.md#jenkins-pipeline) for Jenkins
  inputs and recovery steps.

## Verification and limits

Live Gmail checks covered CC routing, requester/agent replies, `#resolved`,
`#close`, status notifications, onboarding with a conditional laptop task,
offboarding with attachment sharing, SLA warning dispatch, and concurrent intake
of one message without duplicate tickets. `operations.py` contains bench-only
verification utilities; there is no separate test site or isolated email test
suite for this extension. Absconding and non-Gmail providers have not been
verified.

Disable `track_email_status` on the support Email Account to omit Frappe's remote
tracking image while retaining SMTP Sent status.
