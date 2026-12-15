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
pull permissions. If promotion fails after deployment, check the live digest
and finish tagging it before applying a lifecycle policy that expires its CI tag.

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

The deploy script pulls the image, enables maintenance mode, stops the workers
and scheduler, and backs up the database. It saves the previous release
override, writes the new one alongside the base file, reapplies the configurator,
and updates the backend before running `bench migrate`. It reuses the existing
database and site volumes.

If any step fails before migration starts, the script restores the previous
release override, recreates the old configurator and services, and clears
maintenance mode only after the health check passes. If recovery fails, it
reports the saved release snapshot and does not intentionally reopen an
unhealthy site. Once migration starts, automatic rollback is not attempted;
inspect migration failures while the site is in maintenance mode. Recovery for
restart or health-check failures after migration is not automated yet. Reverting
the image alone will not undo a migration. For later manual Compose operations,
use the base file together with the generated `*.release.yml` override.
