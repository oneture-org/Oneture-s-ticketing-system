# Helpdesk domain deployment

Jenkins deploys Caddy after a healthy Helpdesk release has been promoted. It
validates the repository's Caddyfile, copies the deployment files beside the
existing Helpdesk Compose file, and starts the separate Caddy Compose project.
Caddy stays running during later Helpdesk deployments. Its certificate storage
uses the persistent `oneture-caddy-data` volume.

Caddy connects over the existing Helpdesk network. The domain must resolve to
the existing Frappe site on the frontend. On the current installation,
`ticketing.oneture.com` is already an alias for the site in the shared sites
volume. New hosts must provision that alias before cutover.

Enable inbound TCP 80 and 443 in AWS and run the Jenkins deployment before
publishing the DNS record. The defaults are `ticketing.oneture.com` and
`3.108.172.161`. Set `HELPDESK_PUBLIC_DOMAIN` or `HELPDESK_PUBLIC_IPV4` on
the agent to override them. Once Jenkins succeeds, publish the A record for the
domain to the EC2 Elastic IPv4 address.

The `public-url` service waits for matching DNS, a trusted Caddy certificate,
and a successful Frappe ping before setting `host_name` on the site. It uses
the same lock as the Helpdesk deploy to avoid changing site configuration
during maintenance. Jenkins does not wait for DNS or certificate issuance.

Keep the Jenkins deploy health check on the private frontend endpoint. After
DNS propagates, verify the public site and a newly generated invite link. Check
`docker logs oneture-caddy` for certificate issues and
`docker logs oneture-caddy-public-url-1` for the public URL update.
