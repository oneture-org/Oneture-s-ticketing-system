# EC2 deployed source snapshot

This checkout is based on the upstream Helpdesk `v16.3.0` release, commit
`937f42f453c59e0ab4267360a50b687f6d5b3f45`, matching the Helpdesk version running
on EC2. The Oneture Frappe app source used by the deployed image is under
`deployment/oneture_email/`.

The live stack on 2026-12-14 reported:

| App | Version | Source in runtime |
| --- | --- | --- |
| Frappe | 16.63.0 | Pinned official image below |
| Helpdesk | 16.3.0 | This checkout at upstream `v16.3.0` |
| Oneture Email | 0.1.0 | `deployment/oneture_email/` |
| Telephony | 0.0.1 | Included by the official image; no Oneture changes |

`Dockerfile.deployed` keeps the official image pinned for the Frappe and Telephony
runtime, replaces Helpdesk with the source in this checkout, and rebuilds the
Helpdesk frontend. It installs the Oneture app from `deployment/oneture_email/`.

The upstream runtime image is pinned by digest:

`ghcr.io/frappe/helpdesk@sha256:e05c8ed3cae16486d242c8bafba7d1ddeaedf1b57efca8f27c7b95914aa2531c`

No site database, mailbox credentials, customer messages, attachments, or private
site configuration are included in this source tree.

## Jenkins pipeline

Create a Pipeline from SCM job for the trusted Helpdesk release branch with
script path `Jenkinsfile`. Use a dedicated Jenkins agent labeled `helpdesk-host`
that runs on the EC2 host and can use the host's Docker daemon. The agent needs
Git, Bash, AWS CLI, Docker with Compose, curl, and flock. Restrict the agent to
trusted release jobs because access to the host Docker daemon is privileged.

The Jenkinsfile uses Poll SCM to check the job's configured branch about every
two minutes. After pushing this Jenkinsfile for the first time, run the job
once to register the trigger if polling is not already active. Jenkins builds
when it sees changes on the configured branch.

Set `HELPDESK_ECR_REPOSITORY_URI` on the agent to the private repository URI
with no tag. The optional `ECR_REPOSITORY_URI` build parameter overrides it.
The job publishes `ci-<BUILD_NUMBER>` and archives the ECR digest in
`helpdesk-image.txt`. Use one Jenkins job per repository so its build numbers
are unique there.

Set `HELPDESK_AUTO_DEPLOY` to `true` on the agent to deploy after every
successful publish, including on polled runs. With auto deployment disabled,
use the `DEPLOY` checkbox to deploy a manual run.

Before changing the stack, Jenkins archives the backend's previous image
reference in `previous-helpdesk-image.txt`. After the deployment and health
checks pass, Jenkins applies the `release-<BUILD_NUMBER>` tag to the same
manifest in ECR. It verifies the release digest before removing the CI tag.
Builds that skip deployment or fail before promotion keep their CI tags.
For promotion, the agent's ECR role needs `ecr:BatchGetImage`, `ecr:PutImage`,
and `ecr:BatchDeleteImage` on the repository alongside its existing push and
pull permissions. Promotion happens before the application reopens. A failed promotion triggers
rollback and an attempt to remove any partially created release tag. Retain
several successful release images in ECR for recovery.

The deployment agent needs read access to the base Compose file and write
access beside it for the release override and lock. Under **Manage Jenkins →
Nodes → your agent → Configure → Node Properties → Environment variables**,
enter these values for the deployment target:

| Variable | Value |
| --- | --- |
| `HELPDESK_ECR_REPOSITORY_URI` | Private ECR repository URI with no tag |
| `HELPDESK_AUTO_DEPLOY` | `true` to deploy automatically, omit for manual deployment |
| `HELPDESK_COMPOSE_FILE` | Absolute path to the existing Compose file |
| `HELPDESK_COMPOSE_PROJECT` | Existing Docker Compose project name |
| `HELPDESK_SITE` | Frappe site name used with `bench --site` |
| `HELPDESK_HEALTH_URL` | Reachable URL for the site's `/api/method/ping` endpoint |

The Compose file, project, site, and health URL are required when the deployment
stage runs. Keep them in Jenkins or the deployment environment. Configure mailbox
addresses, servers, credentials, and routing records in Frappe Desk.

Set the workspace brand name, sidebar logo, and browser icon in Helpdesk under
**Settings → General → Branding**. The Desk reads these values from the site
when it renders. Keep the configured logo and favicon in the site's persistent
files so later deployments continue to serve them.

The app launcher and installable web app read their release branding from
`helpdesk/public/branding/brand.json`. The bundled Oneture icon also supplies
the fallback for the Helpdesk UI. The icons and iOS startup artwork in
`desk/public/manifest/` are sized copies of that same Oneture logo.

The built Helpdesk UI connects to Socket.IO through `/socket.io` on the same
origin as the page. Configure that proxy route on the frontend. During local
Vite development, set `VITE_SOCKETIO_PORT` if the socket server uses a port
other than `9000`.

Frappe Studio reads its socket port during compilation. If the public Helpdesk
URL includes a port, set `HELPDESK_STUDIO_SOCKET_PORT` on the Jenkins agent to
the public port that proxies `/socket.io`. The image build otherwise uses
`9000`. The temporary build setting is removed from the Frappe config before
the image is finalized.

The pipeline is split by responsibility:

- `publish.sh` builds and publishes the candidate image.
- `deploy.sh` coordinates preparation, backup, migration, verification and promotion under a single deployment lock.
- `rollback.sh` restores the previous release using the persisted deployment phase.
- `promote.sh` manages ECR CI and release tags.
- `runtime.sh` contains the shared Compose and health commands; `site_operations.py` handles Frappe queue and configuration operations.

The deploy script records the live image digest and confirms the prior release
is healthy before changing it. It takes a deployment lock, enables maintenance,
stops the scheduler and ingress, drains the queues and suspends RQ. It then
saves the complete MariaDB database, site configuration and attachments to a
private recovery directory alongside the Compose file. The MariaDB container
must have its existing root password configured through `MYSQL_ROOT_PASSWORD`
or `MARIADB_ROOT_PASSWORD`; credentials stay inside the container.

The script starts the candidate and runs `bench migrate`. HTTP and container
checks run with Frappe in read-only maintenance mode and RQ still suspended.
Release promotion is part of this operation. If migration, startup, health or
promotion fails, the script restores the previous image digest, restores the
pre-migration database and files if migration started, discards jobs created
by that migration, and checks the restored application before reopening it.
A failed build remains failed even when rollback succeeds.

The final reopening is the commit boundary. Once writes or background jobs
can resume, automatic restoration of the old database could discard new
requests. The script retries reopening and retains the recovery snapshot if
it cannot finish. An interrupted process or unsuccessful rollback leaves the
private `*.release.yml.recovery` directory and blocks later deployments until
an operator resolves recovery. The snapshot includes the previous digest,
release override, database, files and phase information. It is removed after
a successful deployment or verified rollback. Keep the base Compose file and
its generated `*.release.yml` override together for manual operations.
