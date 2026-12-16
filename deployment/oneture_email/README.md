# Oneture Helpdesk email configuration

This extension runs on the existing Frappe Helpdesk site. Its source is isolated
under this directory; it does not patch Frappe, Helpdesk, or telephony files.
Configuration is stored in Frappe DocTypes.

## Operator configuration

Open **Oneture Email Settings** in Desk (`/app/oneture-email-settings`). System
Managers can change the support mailbox, intake start date, fallback team, default
type and priority, requester acknowledgement, SLA warning window, routing rules,
and departmental task templates.

For normal tickets, the first eligible active Helpdesk agent in CC is the intended
assignee; the ticket is assigned directly to that user and its team is taken from
the user's HD Team membership. This takes precedence over ticket-type and recipient
routes. Onboarding, offboarding, and absconding retain their configured departmental
routes. If no eligible agent is CC'd, routing checks a ticket-type rule, then a
recipient-address rule, then the fallback team. Team users and assignment rotation
remain available through the native HD Team and linked Assignment Rule for tickets
without a preferred CC assignee. Keep the legacy duplicate Round Robin rules and
status Server Scripts disabled.

Configure the mailbox address, inbound and outbound servers, and authentication in
Frappe's **Email Account**. Select that record as the support mailbox in
**Oneture Email Settings**. The support mailbox goes in the To field, and the
intended agent goes in CC.

After migration, `scheduler.py` configures Frappe's native mailbox pull for every
two minutes and its native Email Queue flush for every minute. The extension also
flushes its notification dispatches every minute and enqueues a flush after new
dispatch records commit. Keep the native Email Queue enabled; it owns SMTP delivery
and SMTP retries.

## Email commands and authorization

Put at most one command at the start of a line in the newly written reply.
Commands in quoted history are removed before parsing.

| Command | Who can use it | Effect |
| --- | --- | --- |
| `#resolved` | Ticket team, current assignee, or manager | Resolves the ticket when no departmental task is pending. |
| `#close` | Requester or manager | Closes the ticket when no departmental task is pending. |
| `#reopen` | Requester, authorized agent, or manager | Reopens a Resolved ticket. |
| `#assign agent@example.com` | Authorized agent | Assigns an agent on the current team. |
| `#team IT` | Authorized agent | Moves the ticket to an enabled team. |

Requester identity is matched against the ticket's `raised_by` address. Agent
identity comes from the ticket team, current assignment, or manager role. Incoming
commands require mailbox authentication even when the sender is the requester.
For agents, the current trust check accepts Google's `mx.google.com` DMARC pass
for the sender domain. Narrow authenticated self-mail checks cover replies sent
through the support mailbox. A different mail provider needs a reviewed trust
adapter before its headers can authorize agent actions. A sender who is neither
the requester nor an authorized agent is retained on the ticket as rejected and
receives an explanatory notification.

If the requester is also an agent, an ordinary reply is treated as a requester
reply. A single explicit `#resolved`, `#assign`, or `#team` command selects their
agent role; `#close` remains a requester action.

Closed tickets cannot move to another status through email, UI, or API saves,
including manager actions. Later replies remain recorded; start a new ticket for
new work. Legacy ticket status Server Scripts remain disabled: the custom email
controller is the sole owner of email status transitions.

The `reopen_closed_tickets` field still exists in **Oneture Email Settings**, but
the current controller does not read it: Closed tickets remain final through email,
UI, and API saves. Do not rely on that setting to reopen a Closed ticket.

## Settings and routing

| Setting | How the runtime uses it |
| --- | --- |
| Enabled | Turns the Oneture email behavior on for the selected support account. |
| Support mailbox | The Email Account record whose incoming and outgoing mail use this workflow. |
| Accept new email from | Ignores older messages during intake; existing tickets are unaffected. |
| Fallback team, default type, default priority | Values used when a request has no stronger routing match or ticket type. |
| Acknowledge new requests | Sends one threaded acknowledgement to the requester and copies the assigned agents/team. |
| SLA warning window | Hourly job window for warning dispatches before ticket SLA deadlines. |
| Routing rules | Optional ticket-type or recipient-address match, with team and optional preferred agent. |
| Departmental workflow tasks | Per-workflow team/type/subject rules, optional body-field condition, included field keywords, and attachment-sharing choice. |

Routing for an ordinary email ticket is: first eligible active agent in CC, exact
ticket-type rule, recipient-address rule, then fallback team. An onboarding,
offboarding, or absconding request skips the CC-assignee shortcut and uses its
departmental rules. When no type is set, the longest enabled ticket-type name
found in the subject is selected before routing.

Email body field extraction is deliberately allowlisted. `config.py` maps known
labels (for example `Employee Code`, `Joining Date`, `Last Working Day`, and
`AWS Region`) to existing ticket fields; arbitrary labels do not create fields.
Workflow task templates can include selected values using comma-separated field
keywords. Attachment copying is opt-in for each task. Settings validation requires
each route to have a ticket type or recipient address, rejects duplicate route
keys, requires preferred agents to belong to the selected team, and requires both
the key and value for a conditional workflow task.

## Requester flow: one Gmail thread

The extension keeps Frappe's mailbox receiver, parser, Communications, ticket
DocType, Email Queue, scheduler, and workers, and replaces selected controller
classes through Frappe hooks. This diagram shows the requester-facing flow.

![Gmail ticket user flow](../../docs/diagrams/oneture-email-user-flow.png)

[Open the editable Excalidraw source](../../docs/diagrams/oneture-email-user-flow.excalidraw).

### Threading details

Incoming messages are linked using Frappe's normal email references first, then
the `[#TICKET]` subject token format, such as `[#HD-00042]`. For app-generated
outgoing mail, `threading.py` writes `In-Reply-To` and `References` headers while
preserving the MIME body and attachments. `Reply-To` points to the support
mailbox. Gmail threads that existed before this app sent its first notification
cannot be merged retroactively.

## Code map and hook entry points

| File | Responsibility |
| --- | --- |
| `oneture_email/hooks.py` | Registers class overrides, document events, and scheduler jobs. Start here to see where Frappe calls the extension. |
| `oneture_email/mail.py` | Support mailbox polling, UID cursor, intake cutoff, duplicate guard, ticket matching, sender authentication, and email body cleanup. |
| `oneture_email/ticket.py` | Ticket defaults, routing hooks, sender role, command authorization, status changes, response times, and notification selection. |
| `oneture_email/config.py` | Settings access, email parsing helpers, known body-field aliases, and routing precedence. |
| `oneture_email/workflows.py` | Onboarding/offboarding/absconding child creation and parent status updates. |
| `oneture_email/notifications.py` | Idempotent dispatch creation, assignment events, retry processing, Email Queue submission, and SLA warnings. |
| `oneture_email/threading.py` | Reply ancestry and safe top-level MIME header updates for generated messages. |
| `oneture_email/install.py` | Settings/dispatch DocTypes, custom fields, settings validation, and initial configuration. |
| `oneture_email/scheduler.py` | Post-migration native Email Account and Email Queue schedule adjustments. |
| `oneture_email/operations.py` | Restricted bench-only mailbox probes and repair utilities; no HTTP endpoints. |

Frappe calls into the extension through `override_doctype_class` for `HD Ticket`,
`Communication`, and `Email Account`; document events for ticket deletion,
Email Queue threading, assignment, and settings; and the scheduler entries in
`hooks.py`. Keep changes in this app rather than patching upstream Frappe or
Helpdesk email source.

## Processing and recovery

The native email receiver, parser, Communication, ticket, ToDo, SLA, and Email Queue
are retained. The app overrides their email integration at documented class hooks.

Start with `hooks.py` to see where Frappe calls the app. `mail.py` receives and
prepares messages. `ticket.py` identifies the sender's role, applies commands
and reply rules, saves the ticket, and chooses notifications. `notifications.py`
hands those notifications to Frappe's Email Queue, and `threading.py` sets their
reply headers.

* Message processing uses a per-message lock, a fresh transaction, and a unique
  incoming message identity. Reprocessing a committed message returns its record.
* Each message's workflow runs once; later native attachment/content saves do not
  reopen or resolve the ticket again. The original body is retained separately.
* Quotes are removed on every incoming save, not only Before Insert. Commands are
  read from new content rather than quoted history.
* The ticket controller recalculates `status_category` from the selected HD Ticket
  Status before native response, resolution, and SLA calculations. Do not remove
  this step as a redundant assignment: native code preserves an existing category.
* Assignment and reply notifications have persistent unique dispatch identities.
  Ticket/dispatch changes commit before mail delivery. The native queue owns SMTP
  retries; dispatch retries only failures in queue creation.
* App notifications keep one shared ticket conversation, with assigned agents
  copied on acknowledgments and relevant requester/agent relays. New ticket
  acknowledgment replaces the redundant initial assignment email. A queue
  before-insert hook writes standard In-Reply-To and References headers while
  preserving the encoded body and attachments. Reply-To points to support, so the
  app can capture and relay a plain Reply. Automatic relays skip direct recipients
  to prevent duplicate delivery. Pending queue IDs keep adjacent notifications
  connected before SMTP runs. Retries retain their original Message-ID and ancestry.
  Existing Gmail threads cannot be retroactively merged; new messages continue the
  latest known ticket conversation.
* A per-mailbox cursor advances after a successful batch, including intentionally
  skipped self-mail and parked machine mail. Failed batches remain replayable.
* Oneture Email Dispatch (`/app/oneture-email-dispatch`) links each event to its
  Email Queue record. `Queued` means handed to Frappe, not delivered. Inspect the
  linked queue status and errors. Sending/uncertain SMTP outcomes need review
  before manual retry to avoid duplicate delivery.
* Ticket deletion removes its internal dispatch records in the same database
  transaction. A linked Email Queue entry that still exists must be marked
  `Sent` before deletion can proceed. Sent emails remain in Email Queue history.
* Pending/Error dispatches retry through the scheduler. A permanently invalid
  incoming email is retained by native Unhandled Email and reported in Error Log.

### Operational checks

| Symptom | Check |
| --- | --- |
| New mail is not becoming a ticket | Check the selected Email Account's IMAP connection, `Oneture Email Settings.enabled`, `intake_from`, the mailbox pull Scheduled Job Type, and Frappe Error Log / Unhandled Email. The per-account UID cursor is stored in the hidden `custom_email_last_uid` field. |
| An agent's reply or command is rejected | Check that the sender is on the ticket team, is assigned, or is a manager; then inspect the incoming message's trusted Gmail `Authentication-Results` header. A different provider is not trusted by default. |
| A notification is missing | Open **Oneture Email Dispatch** and follow its Email Queue link. `Queued` means Frappe accepted the job, not that SMTP delivered it. Review queue status and error before retrying. |
| Duplicate notifications are suspected | Compare the dispatch event identity and linked Email Queue record. Dispatch creation is idempotent; a Sent/uncertain SMTP outcome needs review before any manual resend. |
| Email conversation lost threading | Check the newest generated Email Queue message's `In-Reply-To`, `References`, and `Message-ID`. Existing Gmail threads cannot be retroactively joined. |
| Oneture hooks appear inactive after an image rebuild | Recreate the `configurator` service with `compose up`, then verify `oneture_email` is present in `sites/apps.txt` and the Email Account controller is `oneture_email.mail.EmailAccount`. |

The native Email Account poll is configured to `*/2 * * * *`; both native queue
flush and Oneture dispatch flush run every minute. Verify the Scheduled Job Type
records after migrations if those timings appear stale.

## Departmental workflows

The workflow kind is inferred from the subject or ticket type. Only a new,
authenticated requester message from an HR or HROps team member starts an
onboarding, offboarding, or absconding workflow. The parent remains the requester's
main ticket; each configured task becomes a linked native child ticket with its
own email thread. Each task has a unique identity derived from parent, workflow,
and task key, so a retried workflow does not create duplicate children.

Settings contains task types, teams, subject labels, field inclusion keywords,
conditions such as `laptop required: yes`, and attachment sharing. Parent attachments
are not automatically distributed to every department; sharing is opt-in per task.
The requester gets a workflow summary. Departmental replies use their own threads.
When all child tickets have the Resolved status category, the parent becomes
Resolved and the requester can close it. If a child later becomes unresolved,
the parent is reopened to its configured reopen status. A pending child prevents
manual parent resolution and closure.

## Deployment and rollback

See [Jenkins pipeline](../../DEPLOYED-SOURCE.md#jenkins-pipeline) for image
builds and site updates. Keep all Python-serving containers on the same image.

The regular Jenkins release builds the complete Helpdesk v16 image with the root
[`Dockerfile.deployed`](../../Dockerfile.deployed), including this app. The
`deployment/oneture_email/Dockerfile` builds a separate extension-only image from
the pinned upstream Helpdesk base. The adjacent `deploy.py` and `refresh.py` are
manual install/refresh paths for an existing stack. Treat those as an alternative
to the Jenkins release path: they edit or recreate Compose services differently,
so do not run them against a Jenkins-managed release without first reviewing the
active Compose files and image references.

The manual helpers `deploy.py` and `refresh.py` also read
`HELPDESK_COMPOSE_FILE`, `HELPDESK_COMPOSE_PROJECT`, and `HELPDESK_SITE` from
the environment. `deploy.py` additionally needs `HELPDESK_IMAGE` and is for
initial setup. Configure the default incoming Email Account before using it.
If initializing by hand, `oneture_email.install.configure` can take the
Email Account record name as its `account_name` argument. Existing support
mailbox settings take precedence. Use `refresh.py` for an already installed
site.

Before `bench migrate` starts, the deploy script restores the previous Compose
release, recreates the prior services, and reopens the site only after its health
check passes. It preserves the previous release snapshot if that recovery fails.
Once migration starts, it does not automatically roll back; it leaves the previous
release snapshot for manual recovery. Restart and health-check failures after
migration are not automated yet. A rollback after migration starts needs a
matching database/site configuration and Compose image. Removing only the image
while the site still lists `oneture_email` will break imports. Preserve a fresh
backup of messages received since deployment before any database restoration.

## Live verification

`operations.py` contains operator-only bench utilities to check mailbox connectivity,
send tagged emails using stored test-mailbox credentials, and read tagged messages
with IMAP BODY.PEEK. They expose no HTTP methods and never return credentials. No
separate test site or suite is used.

Verified live through the configured Gmail accounts:

* An onboarding request with `Laptop Required: No` created the HR, HROps, and IT tasks,
  created no laptop task, and completed through agent `#resolved` plus requester
  `#close`.
* Normal HR document, IT access, and DevOps Amazon resource requests were routed to their
  teams, answered by email, resolved by the assigned agents, and closed by the requester.
* An offboarding request created HR, HROps, DevOps, and IT child tickets. The attached
  synthetic document was copied onto each child and arrived with all four assignment
  emails. Each team resolved its task by email; the parent resolved after the last child
  and closed after the requester sent `#close`.
* A command-originated status notification gap was found and fixed: successful
  `#resolved`, `#close`, and `#reopen` status changes now send a status email to
  the requester without a duplicate email echoing the command. A cleanup lifecycle run
  verified the requester received both `Resolved` and `Closed` messages in Gmail.
* The scheduled mailbox poll processed requester and agent replies, including an
  authenticated self-reply from the support mailbox. A tested SLA
  warning was dispatched to the native email queue.
* A concurrent intake check confirmed that the same message created one ticket.

These live checks cover the installed Helpdesk site and the configured Gmail accounts.
The absconding variant and other mail providers have not been exercised yet; this does
not establish behavior for every possible operator-configured workflow rule.

Parent assignment emails to the HR/HROps requester are suppressed for employee
workflows. Acknowledgement, workflow summary, departmental assignments, and status
notifications remain enabled. Child changes still add parent activity comments;
all completed children resolve the parent, which the requester can close.

After rebuilding the extension image, recreate `configurator` with `compose up`,
not just `compose start`: an old configurator container can rewrite `sites/apps.txt`
without `oneture_email`, bypassing the extension despite its installed-app record.
Verify the live Email Account controller is `oneture_email.mail.EmailAccount`.

For normal email requests, an active enabled agent in CC is directly assigned and
their team membership determines the ticket team, regardless of the recognized
ticket type. Onboarding, offboarding, and absconding keep their configured
departmental routing. Active support mailboxes are excluded from assignee matching;
inactive legacy mailbox configurations do not prevent an active agent from being
selected. Existing ticket routing and assignments are not recalculated.

Disable `track_email_status` on the support Email Account to omit Frappe's remote
tracking image from outgoing mail. SMTP Sent status remains available.
