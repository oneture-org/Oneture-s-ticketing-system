# Oneture Helpdesk

Oneture Helpdesk is an internal service desk built on Frappe Helpdesk. Employees
raise and follow requests by email; agents work tickets in the Helpdesk Desk at
`/helpdesk` and can reply by email or in the Desk. The inherited customer portal
and knowledge base are served at `/help`.

This repository is the deployable Helpdesk v16 source and Oneture customization.
It contains the full Helpdesk app, its Vue interfaces, and the `oneture_email`
Frappe app that owns Oneture's email intake, commands, routing, notifications,
and employee workflows. Runtime versions and the pinned base image are recorded
in [DEPLOYED-SOURCE.md](DEPLOYED-SOURCE.md).

## System architecture

![Oneture Helpdesk system architecture](docs/diagrams/oneture-helpdesk-architecture.png)

[Open the editable Excalidraw source](docs/diagrams/oneture-helpdesk-architecture.excalidraw).

Caddy terminates HTTPS and proxies to the Helpdesk frontend. The frontend routes
requests to Frappe and the WebSocket service. Caddy runs as a separate Compose
project: Jenkins application releases do not update or restart it. The app stack
uses Frappe's MariaDB, Redis, workers, and scheduler; Frappe's Email Account and
Email Queue handle the mailbox connection and SMTP delivery.

## Main request flows

### Email request

1. An employee emails the support mailbox and may CC the agent they want to own
   the request.
2. Frappe polls the support mailbox every two minutes. The Oneture Email app
   identifies a new request or matches a reply to an existing ticket, then
   parses supported request fields and routes the ticket.
3. The app stores the email as a ticket Communication and creates idempotent
   notification dispatch records. Frappe's Email Queue sends notifications and
   owns SMTP delivery retries.
4. Replies remain on the ticket conversation. A requester reply reopens a
   Resolved ticket; Closed tickets are final.

### Employee lifecycle request

An authenticated HR/HROps onboarding, offboarding, or absconding email can create
departmental child tickets from the task rules in Oneture Email Settings. Each
team works its own ticket thread. The parent resolves after every child reaches
the Resolved status category, then the requester can close it.

## Ticket commands

Put one command at the start of a new line in the newly written part of an email
reply. Commands in quoted history are stripped before processing. Commands need
an authenticated message from the configured mailbox trust path.

| Command | Who can use it | Effect |
| --- | --- | --- |
| `#resolved` | Ticket team, assigned agent, or manager | Resolves the ticket, if no departmental child remains pending. |
| `#close` | Requester or manager | Closes the ticket, if no departmental child remains pending. |
| `#reopen` | Authorized participant | Reopens a Resolved ticket. Closed tickets remain final. |
| `#assign agent@oneture.com` | Authorized agent | Assigns an agent on the current team. |
| `#team DevOps` | Authorized agent | Moves the ticket to an enabled team. |

The detailed actor rules, mailbox trust checks, routing order, retry behavior,
and operator recovery steps are in the [Oneture Email onboarding and operations
guide](deployment/oneture_email/README.md).

## Code map

| Path | Responsibility |
| --- | --- |
| `helpdesk/` | Frappe Python app: ticket APIs and controllers, permissions, DocTypes, search, SLAs, and integrations. |
| `desk/` | Vue 3 agent Desk, built as the Helpdesk frontend. |
| `studio/helpdesk/` | Customer portal and knowledge base at `/help`. Read its [development guide](studio/README.md) before changing Studio pages. |
| `shared/src/` | TypeScript shared between the Desk and portal. |
| `realtime/` | Socket.IO service used for live ticket and Desk updates. |
| `deployment/oneture_email/oneture_email/` | Oneture overrides, routing, workflow, notification, and email-threading logic. |
| `deployment/oneture_email/oneture_email/hooks.py` | Frappe hook registry and scheduler registration for the extension. |
| `Dockerfile.deployed` | Production image build: pinned upstream runtime plus this checkout and the Oneture app. |
| `Jenkinsfile`, `deployment/pipeline/` | Image publishing, deployment, health checks, and release-tag promotion. |
| `deployment/caddy/` | Caddy Compose and Caddyfile sources; production Caddy is managed independently on the host. |
| `DEPLOYED-SOURCE.md` | Runtime baseline, Jenkins setup, deployment inputs, and rollback boundary. |
| `CONTEXT.md` | Additional domain definitions for knowledge-base behavior and SLA working hours. |

## Important behavior and invariants

- For ordinary email tickets, the first eligible active Helpdesk agent in CC is
  assigned directly and determines the team. This precedes configured ticket
  type and recipient routes. Onboarding, offboarding, and absconding use their
  configured departmental routes instead.
- If there is no eligible CC agent, routing checks a ticket-type rule, then a
  recipient-address rule, then the fallback team. A ticket type can also be
  inferred from the longest matching enabled type name in the subject.
- Requester replies may be handled by matching the sender address. Agent identity
  and ticket commands from inbound mail require the supported authentication
  result. Currently that trust check is built for Gmail's `mx.google.com` DMARC
  result, with narrow checks for authenticated replies sent through the support
  mailbox. Other mailbox providers need an explicit trust adapter.
- One successful email acknowledgement also notifies the assigned team; a
  separate first assignment message is suppressed to avoid a duplicate thread.
- Native `Email Queue` status `Not Sent` or `Sending` is not delivery. Check the
  linked Email Queue row for the result and SMTP error. Do not manually resend an
  uncertain delivery without reviewing it first.
- Keep the legacy duplicate Round Robin assignment rules and status Server
  Scripts disabled. The Oneture ticket controller owns email status transitions.
- Keep the `configurator`, backend, frontend, WebSocket, workers, and scheduler
  on the same deployed image. After rebuilding the extension, recreate the
  configurator; an old configurator can rewrite `sites/apps.txt` without the
  Oneture app.

## Development and release notes

The production image is built by `Dockerfile.deployed` from this checkout. It
uses a pinned official Helpdesk image for the Frappe runtime, replaces the
prebuilt Helpdesk source with this repository, builds the Desk and Studio assets,
and installs `deployment/oneture_email/`.

The root `docker/docker-compose.yml` and `docker/init.sh` are legacy local
bootstrap helpers: `init.sh` creates a Frappe v15 bench and fetches upstream
Helpdesk `main`. They do **not** reproduce this v16 deployed checkout. Use the
project's Frappe v16 development bench and install this source as the Helpdesk
app plus `deployment/oneture_email` as the Oneture app. Production Compose inputs
and release procedures are maintained on the deployment host and documented in
[DEPLOYED-SOURCE.md](DEPLOYED-SOURCE.md).

Jenkins builds and publishes a digest-addressed image to the private registry.
When deployment is enabled, it records the running image, drains background jobs,
blocks writes, and saves the database, site configuration and attachments. It
migrates the candidate, checks health in read-only maintenance mode and promotes
the image before reopening the application. A failure before reopening restores
the previous image and, if migration began, the database and files. Unfinished
recovery snapshots block subsequent deployments until inspected. Caddy has its
own Compose files and persistent certificate data.

Do not put site databases, mailbox credentials, customer messages, attachments,
or private site configuration in this source tree. Keep mailbox/routing settings
in Frappe Desk and deployment values in the protected Jenkins/host environment.

## Onboarding reading order

1. Read this overview and the [Oneture Email guide](deployment/oneture_email/README.md).
2. Read [deployment and release notes](DEPLOYED-SOURCE.md) before touching builds,
   migrations, or the production Compose stack.
3. Read [Studio development notes](studio/README.md) before changing the customer
   portal or knowledge base.
4. Trace an email change from `deployment/oneture_email/oneture_email/hooks.py`,
   then into `mail.py`, `ticket.py`, `workflows.py`, `notifications.py`, and
   `threading.py` as applicable.
