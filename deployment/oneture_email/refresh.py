"""Refresh an installed extension after building the replacement image."""
import os
import subprocess

PREFIX = ["docker", "compose", "-p", os.environ["HELPDESK_COMPOSE_PROJECT"], "-f", os.environ["HELPDESK_COMPOSE_FILE"]]
BENCH = PREFIX + ["exec", "-T", "backend", "bench", "--site", os.environ["HELPDESK_SITE"]]


def run(args):
    subprocess.run(args, check=True)


run(BENCH + ["set-maintenance-mode", "on"])
run(PREFIX + ["stop", "scheduler", "queue-short", "queue-long"])
run(PREFIX + ["up", "--no-deps", "--force-recreate", "--exit-code-from", "configurator", "configurator"])
run(PREFIX + ["up", "-d", "--no-deps", "backend"])
run(BENCH + ["execute", "oneture_email.install.ensure_schema"])
run(BENCH + ["clear-cache"])
run(BENCH + ["set-maintenance-mode", "off"])
run(PREFIX + ["up", "-d", "--no-deps", "queue-short", "queue-long", "scheduler"])
