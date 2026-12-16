# Caddy on EC2

Caddy runs as an independent Docker Compose project on EC2. Jenkins application
deployments do not install, restart, or reconfigure it. The server-side files in
`~/oneture-caddy` are the active configuration. Certificate state is kept in
the persistent `oneture-caddy-data` volume.

## Initial setup

Copy the Compose file and Caddyfile to EC2, then start Caddy:

```sh
ssh -i /home/keerthan/Downloads/internal-ticketing-system.pem ec2-user@3.108.172.161 'mkdir -p ~/oneture-caddy'
scp -i /home/keerthan/Downloads/internal-ticketing-system.pem deployment/caddy/Caddyfile deployment/caddy/compose.yml ec2-user@3.108.172.161:oneture-caddy/
ssh -i /home/keerthan/Downloads/internal-ticketing-system.pem ec2-user@3.108.172.161
docker pull caddy:2-alpine
docker compose -p oneture-caddy -f ~/oneture-caddy/compose.yml up -d
```

The Compose project joins the existing `helpdesk_prod_setup_default` network
and proxies `ticketing.oneture.com` to the Helpdesk frontend. Allow inbound TCP
80 and 443 in the EC2 security group. Caddy can start before DNS is created and
will obtain its certificate after `ticketing.oneture.com` resolves to the
Elastic IP.

## Adding or changing a domain

Create the domain's A record pointing to the EC2 Elastic IP. Add a Caddy site
block to the server-side `~/oneture-caddy/Caddyfile` for each hostname and its
upstream. Validate and reload without restarting Caddy:

```sh
docker exec oneture-caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
docker exec oneture-caddy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile
```

After HTTPS works, set the Helpdesk public URL if its hostname changed:

```sh
docker exec helpdesk_prod_setup-backend-1 bench --site 35.154.149.177.nip.io set-config host_name https://ticketing.oneture.com
```

For a new Helpdesk hostname, add a symlink under the shared Frappe `sites`
directory pointing at `35.154.149.177.nip.io` before routing traffic to it.
Keep existing Caddy host blocks if old email links must continue to work.

Keep Jenkins behind access controls. Do not expose its backend port publicly.
