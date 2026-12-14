"""Install the extension on an existing site using a locally built image."""
import datetime
import os
import pathlib
import shutil
import subprocess

import yaml

COMPOSE = pathlib.Path(os.environ["HELPDESK_COMPOSE_FILE"])
PROJECT = os.environ["HELPDESK_COMPOSE_PROJECT"]
SITE = os.environ["HELPDESK_SITE"]
IMAGE = os.environ["HELPDESK_IMAGE"]


def run(*args):
    subprocess.run(args, check=True)


def bench(*args):
    compose("exec", "-T", "backend", "bench", "--site", SITE, *args)


def compose(*args):
    run("docker", "compose", "-p", PROJECT, "-f", str(COMPOSE), *args)


stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
shutil.copy2(COMPOSE, COMPOSE.with_name(f"{COMPOSE.stem}-before-email-{stamp}{COMPOSE.suffix}"))
data = yaml.safe_load(COMPOSE.read_text())
for name, service in data["services"].items():
    if service.get("image", "").startswith("ghcr.io/frappe/helpdesk"):
        service["image"] = IMAGE
COMPOSE.write_text(yaml.safe_dump(data, sort_keys=False))
bench("set-maintenance-mode", "on")
compose("stop", "scheduler", "queue-short", "queue-long")
compose("up", "-d", "--no-deps", "backend")
compose("exec", "-T", "backend", "sh", "-c", "grep -qxF oneture_email sites/apps.txt || printf '\noneture_email\n' >> sites/apps.txt")
bench("install-app", "oneture_email")
bench("execute", "oneture_email.install.configure")
bench("migrate", "--skip-search-index")
compose("up", "-d", "--no-deps", "queue-short", "queue-long", "scheduler", "frontend", "websocket")
bench("set-maintenance-mode", "off")
print("Email configuration deployed; live verification follows.")
