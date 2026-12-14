# Oneture Helpdesk email configuration

This extension runs on the existing Frappe Helpdesk site. It does not modify Frappe,
Helpdesk, or telephony source files. The Dockerfile pins the original Helpdesk image
by digest and adds the `oneture_email` app. Configuration is stored in Frappe DocTypes.

## Operator configuration

Open **Oneture Email Settings** in Desk (`/app/oneture-email-settings`). System
Managers can change the support mailbox, intake start date, fallback team, default
type and priority, requester acknowledgement, closed-ticket reopening policy,
SLA warning window, routing rules, and departmental task templates.

For normal tickets, the first active Helpdesk agent in CC is the intended assignee;
the ticket is assigned directly to that user and its team is taken from the user's
HD Team membership. This takes precedence over ticket-type and recipient routes.
Onboarding, offboarding, and absconding retain their configured departmental routes.
If no eligible agent is CC'd, configured recipient and ticket-type rules apply before
the fallback team. Team users and assignment rotation remain available through the
native HD Team and linked Assignment Rule for tickets without a preferred CC assignee.
Keep the legacy Round Robin duplicates and Server Scripts disabled.

Configure the mailbox address, inbound and outbound servers, and authentication in
Frappe's **Email Account**. Select that record as the support mailbox in
**Oneture Email Settings**. The support mailbox goes in the To field, and the
intended agent goes in CC.

The mailbox poll is configured to run every minute through the native Scheduled
Job Type. Keep the native Email Queue enabled; it owns SMTP retries and delivery.

## Email commands

Put one command at the start of a line in the newly written reply:

* `#resolved` — ticket team or a manager resolves the ticket.
* `#close` — requester or a manager closes it.
* `#reopen` — participant reopens a resolved ticket. Closed tickets are final.

Closed tickets cannot move to another status through email, UI, or API saves,
including manager actions. Later replies remain recorded; start a new ticket for
new work. Legacy ticket status Server Scripts remain disabled: the custom email
controller is the sole owner of email status transitions.
* `#assign agent@example.com` — authorized agent assigns within the existing team.
* `#team IT` — authorized agent changes to an enabled team.

Replies require the requester, ticket team, current assignee, or a manager. External
agent identity and commands require Gmail's authenticated DMARC result. Headers from
another mailbox provider need a reviewed trust adapter before enabling commands.
Rejected messages stay on the ticket and receive an explanatory notification.

## Processing and recovery

The native email receiver, parser, Communication, ticket, ToDo, SLA, and Email Queue
are retained. The app overrides their email integration at documented class hooks.

* Message processing uses a per-message lock, a fresh transaction, and a unique
  incoming message identity. Reprocessing a committed message returns its record.
* Each message's workflow runs once; later native attachment/content saves do not
  reopen or resolve the ticket again. The original body is retained separately.
* Quotes are removed on every incoming save, not only Before Insert. Commands are
  read from new content rather than quoted history.
* Assignment and reply notifications have persistent unique dispatch identities.
  Ticket/dispatch changes commit before mail delivery. The native queue owns SMTP
  retries; dispatch retries only failures in queue creation.
* App notifications keep one shared ticket conversation, with assigned agents
  copied on acknowledgments and relevant requester/agent relays. New ticket
  acknowledgment replaces the redundant initial assignment email. A queue
  before-insert hook writes standard In-Reply-To and References headers while
  preserving the encoded body and attachments. Reply-To points to support; the
  message asks participants to use Reply All, while a plain Reply remains captured
  and relayed. Direct recipients are excluded from automatic relays to prevent
  duplicate delivery. Pending queue IDs participate so adjacent notifications stay
  connected before SMTP runs; retries retain their original Message-ID and ancestry.
  Existing Gmail threads cannot be retroactively merged; new messages continue the
  latest known ticket conversation.
* A per-mailbox cursor advances after a successful batch, including intentionally
  skipped self-mail and parked machine mail. Failed batches remain replayable.
* Oneture Email Dispatch (`/app/oneture-email-dispatch`) links each event to its
  Email Queue record. `Queued` means handed to Frappe, not delivered. Inspect the
  linked queue status and errors. Sending/uncertain SMTP outcomes need review
  before manual retry to avoid duplicate delivery.
* Pending/Error dispatches retry through the scheduler. A permanently invalid
  incoming email is retained by native Unhandled Email and reported in Error Log.

## Departmental workflows

HR/HROps requests identified as onboarding, offboarding, or absconding retain the
parent ticket and create linked native child tickets. Each task has a unique identity
derived from parent, workflow, and task key. Creation is transactional and repeatable.

Settings contains task types, teams, subject labels, field inclusion keywords,
conditions such as `laptop required: yes`, and attachment sharing. Parent attachments
are not automatically distributed to every department; sharing is opt-in per task.
The requester gets a workflow summary. Departmental replies use their own threads.
When all tasks are resolved/closed the parent becomes Resolved; the requester can
then close it. An unresolved task prevents parent resolution/closure.

## Deployment and rollback

See [Jenkins pipeline](../../DEPLOYED-SOURCE.md#jenkins-pipeline) for image
builds and site updates. Keep all Python-serving containers on the same image.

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
  `#resolved`, `#close`, and `#reopen` status changes now send a status email to the
  requester without a duplicate email echoing the command. A cleanup lifecycle run
  verified the requester received both `Resolved` and `Closed` messages in Gmail.
* The one-minute mailbox poll processed requester and agent replies, including an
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
