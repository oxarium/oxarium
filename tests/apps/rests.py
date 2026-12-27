#!/usr/bin/env python3
"""containerd may rest while the health of an app is looked at (apps.sh, at the end of `together`).

    rests.py STATE.json OUT.jsonl

The agent stops containerd when it has had nothing to do for a minute. An app comes to the others of this server that has a first
service whose work is done at once, and a health command that leaves a line each time: containerd stops, stays down for two
minutes, and all that time the health is looked at.
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "one-server")]
import apps  # noqa: E402 - the client of the store
import drive  # noqa: E402 - the gate's own client

# The agent asks an app that is well no more often than this, whatever its file says.
EVERY_S = 30
STOPS_WITHIN_S, STAYS_S = 180, 120
FILE = f"""\
services:
  first:
    image: busybox:1.37
    command: ["true"]
  page:
    image: busybox:1.37
    command: ["sh", "-c", "mkdir -p /www && echo 0 > /www/index.html && exec httpd -f -p 8080 -h /www"]
    healthcheck:
      test: ["CMD-SHELL", "date +%s >> /www/index.html"]
      interval: {EVERY_S}s
      timeout: 3s
    depends_on:
      first:
        condition: service_completed_successfully
    ports: ["8080:8080"]
"""


def rests():
    return drive.on_machine("sh", "-c", "systemctl is-active containerd || true") == "inactive"


def measure(state):
    me, projects = apps.owner(state), []
    apps.install(me, state["workspace"], {"compose": FILE}, "Looked at", projects)
    url = apps.address(me, projects[0])

    def looks():
        """When its health was looked at, by the clock of the server."""
        status, said = apps.Page().open(url, timeout=10)
        return [int(line) for line in said.split()] if status == 200 else []

    drive.wait("the health of the app", lambda: len(looks()) > 1, 90, 1)
    began = time.time()
    drive.wait("containerd stops", rests, STOPS_WITHIN_S, 2)
    stopped, awake = time.time(), 0
    while time.time() < stopped + STAYS_S:
        time.sleep(2)
        awake += not rests()
    now = int(drive.on_machine("date", "+%s"))
    during = sum(1 for at in looks() if now - STAYS_S <= at <= now)
    wrong = []
    if awake:
        wrong.append(f"it ran again in {awake} of {STAYS_S // 2} looks")
    # A look takes a moment itself, so the last of them may lie outside.
    if during < STAYS_S // EVERY_S - 1:
        wrong.append(f"the health was looked at {during} times in {STAYS_S} s")
    return {"stops_after_s": round(stopped - began), "looks": during} | ({"error": "; ".join(wrong)} if wrong else {})


def main(state_path, out_path):
    began, row = time.time(), {"test": "containerd rests while the health of an app is looked at"}
    try:
        row |= measure(json.load(open(state_path)))
    except Exception as error:  # noqa: BLE001 - written down like every other step
        row["error"] = " ".join(f"{error}".split())[:1500]
    row |= {"ok": "error" not in row, "seconds": round(time.time() - began, 1)}
    with open(out_path, "a") as f:
        f.write(json.dumps(row) + "\n")
    print(apps.line(row), flush=True)
    return not row["ok"]


if __name__ == "__main__":
    apps.names_lead_to_the_edge()
    sys.exit(main(*sys.argv[1:]))
