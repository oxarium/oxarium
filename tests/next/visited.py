#!/usr/bin/env python3
"""An app that closes after each answer sleeps only when nobody comes (new-version.sh).

    visited.py there STATE.json OUT.jsonl     a project of its own with Python's own server, asleep after a minute
    visited.py visits STATE.json OUT.jsonl    five minutes with a visit every ten seconds, then nobody

Every 15 s the agent looks who is connected to an app. Python's own server has a connection open for milliseconds, as PHP's
and gunicorn's default worker, so whoever was there has gone by then. The second part runs beside other steps: it looks with
a token of its own, since a code signs in once. env: as upgrade.py.
"""
import contextlib
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import upgrade  # noqa: E402 - its paths lead to the others
from upgrade import apps, drive  # noqa: E402

IMAGE = "docker.io/library/python:3.14-alpine@sha256:9d944bbbe74e157fd2489f44c5217fdf29c5edde90a11f1a99626570ae0ce193"
SERVICE = """[services.web]
kind = "web"
port = 8080
start = "exec python3 -m http.server 8080 --directory /usr/local/include"
health = { path = "/", interval_s = 10, timeout_s = 2, start_timeout_s = 60 }
"""


def visit(url):
    """A visitor with a connection of their own; the seconds until the whole page is there."""
    began = time.monotonic()
    request = urllib.request.Request(url, headers={"User-Agent": drive.BROWSER})
    with urllib.request.urlopen(request, timeout=30, context=drive.tls()) as answer:
        if answer.status != 200 or not answer.read():
            raise RuntimeError(f"the page: {answer.status}")
    return round(time.monotonic() - began, 2)


def answers(url):
    """The way to a new app is there a moment after its deployment."""
    with contextlib.suppress(OSError, RuntimeError):
        visit(url)
        return True


def put_to_sleep(app):
    """How often the agent has done that to it."""
    ids = apps.platform(f"SELECT id FROM instances WHERE service_id = '{app['service']}'").split()
    said = drive.on_machine("journalctl", "-u", "oxarium-node", "--since", f"@{app['since']}", "--no-pager", "-o", "cat")
    return sum("to sleep" in line and any(i in line for i in ids) for line in said.splitlines())


def there(state_path, out):
    state = upgrade.load(state_path)
    owner = drive.owner_of(state)

    def one():
        project = owner.call("POST", f"/v1/workspaces/{state['workspace']}/projects", {"name": "Visited"})
        environment = next(e for e in owner.call("GET", f"/v1/projects/{project['id']}/environments")["data"] if e["kind"] == "production")
        place = f"/v1/environments/{environment['id']}"
        images = {"type": "images", "images": {"web": IMAGE}, "config": SERVICE}
        apps.deployed(owner, owner.call("POST", f"{place}/deployments", {"source": images})["id"])
        service = next(s for s in owner.call("GET", f"{place}/services")["data"] if s["service_name"] == "web")["service_id"]
        owner.call("PATCH", f"{place}/services/{service}", {"sleep_after_s": 60})
        token = {"name": "visited", "scopes": ["projects:read", "deployments:read"], "project_id": project["id"], "expires_in_days": 1}
        state["visited"] = {
            "url": f"https://web-{project['ref']}.apps.{drive.DOMAIN}/", "at": f"{place}/services/{service}", "service": service,
            "since": int(time.time()), "token": owner.call("POST", f"/v1/workspaces/{state['workspace']}/tokens", token)["token"],
        }
        drive.wait("its page", lambda: answers(state["visited"]["url"]), seconds=60, every=2)
        upgrade.save(state, state_path)

    return apps.step(out, "an app that closes after each answer: Python's own server, asleep after a minute", one)


def visits(state_path, out):
    state = upgrade.load(state_path)
    app, reader = state["visited"], drive.Client(state["visited"]["token"])

    def awake():
        took, asleep, began = [], [], time.monotonic()
        while time.monotonic() - began < 300:
            took.append(visit(app["url"]))
            asleep += [round(time.monotonic() - began)] if reader.call("GET", app["at"])["status"] == "sleeping" else []
            time.sleep(max(0, began + 10 * len(took) - time.monotonic()))
        times = put_to_sleep(app)
        if asleep or times:
            raise RuntimeError(f"put to sleep {times} times under its visitors, seen asleep after {asleep} s; the slowest visit {max(took)} s")
        return {"visits": len(took), "slowest_s": max(took)}

    def alone():
        began = time.monotonic()
        drive.wait("sleep without visitors", lambda: reader.call("GET", app["at"])["status"] == "sleeping", seconds=180, every=3)
        slept = round(time.monotonic() - began)
        return {"asleep_after_s": slept, "wakes_in_s": visit(app["url"])}

    ok = apps.step(out, "it stays awake with a visit every ten seconds, for five minutes", awake)
    return apps.step(out, "it sleeps once nobody comes, although its health is asked for, and wakes for the next one", alone) and ok


if __name__ == "__main__":
    parts = {"there": there, "visits": visits}
    if len(sys.argv) != 4 or sys.argv[1] not in parts:
        sys.exit(__doc__)
    apps.names_lead_to_the_edge()
    sys.exit(0 if parts[sys.argv[1]](*sys.argv[2:]) else 1)
