#!/usr/bin/env python3
"""Many small projects on one server: each has a database and an app with the default size and the
default sleep, so most of them sleep most of the time. They are made one after the other, each is
visited as soon as it is live, and then all of them in turn.

  many.py up STATE.json PROJECTS OUT.jsonl
                                 makes projects until there are PROJECTS (the site of drive.py setup
                                 is the first), and visits each one once
  many.py visit STATE.json ROUNDS OUT.jsonl
                                 a first visit to each project in turn, ROUNDS times: the page reads
                                 and writes the project's database
  many.py report OUT.jsonl MEMORY.txt PROJECTS RESULT.json
                                 the result as Markdown; exit 1 when a project is missing, a visit
                                 failed or something was ended for memory

env: as drive.py. OUT.jsonl holds no secrets.
"""
import importlib.util
import json
import os
import statistics
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("drive", os.path.join(HERE, "drive.py"))
drive = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(drive)


def owner_of(state):
    password = open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip()
    return drive.sign_in(os.environ["ADMIN_EMAIL"], password, state["totp_secret"])


def note(out, **line):
    with open(out, "a") as f:
        f.write(json.dumps(line) + "\n")


def awake(owner, project):
    """(app, database): whether each of the two runs, as the console shows it."""
    environment = f"/v1/environments/{project['environment']}"
    services = owner.call("GET", f"{environment}/services")["data"]
    web = next(s for s in services if s["service_name"] == "web")
    return web["status"] != "sleeping", owner.call("GET", f"{environment}/database")["status"] != "sleeping"


def first_visit(project, opener):
    """One request, no second try: (seconds, what went wrong or None)."""
    start = time.monotonic()
    try:
        drive.visit(project, opener, "/")
        return time.monotonic() - start, None
    except Exception as error:  # noqa: BLE001 - counted, the next project is visited all the same
        return time.monotonic() - start, str(error)[:400]


def browser():
    return urllib.request.build_opener(urllib.request.HTTPSHandler(context=drive.tls()))


def up(state_path, count, out):
    state = json.load(open(state_path))
    owner, opener = owner_of(state), browser()
    projects = [{"name": "Site", "environment": state["environment"], "app": state["app"]}]
    for number in range(2, count + 1):
        name, start = f"Site {number}", time.monotonic()
        try:
            made, env, _ = drive.make_site(owner, state["workspace"], name)
        except RuntimeError as error:
            note(out, kind="refused", project=name, why=str(error)[:600])
            print(f"{name}: {error}", file=sys.stderr)
            break
        host = f"web-{made['ref']}.apps.{drive.DOMAIN}"
        subprocess.run(["sudo", "tee", "-a", "/etc/hosts"], input=f"{os.environ.get('EDGE', '127.0.0.1')} {host}\n",
                       text=True, check=True, stdout=subprocess.DEVNULL)
        project = {"name": name, "environment": env["id"], "app": f"https://{host}"}
        projects.append(project)
        live = time.monotonic() - start
        seconds, wrong = first_visit(project, opener)
        note(out, kind="made", project=name, seconds=round(live, 1), visit_s=round(seconds, 3), error=wrong,
             awake=[awake(owner, p) for p in projects])
        print(f"{name}: live after {live:.0f} s, first visit {seconds:.2f} s{f', failed: {wrong}' if wrong else ''}")
    state["projects"] = projects
    fd = os.open(state_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(state, f)


def visit(state_path, rounds, out):
    state = json.load(open(state_path))
    owner, opener = owner_of(state), browser()
    for turn in range(1, rounds + 1):
        for project in state["projects"]:
            before = awake(owner, project)
            seconds, wrong = first_visit(project, opener)
            note(out, kind="visit", round=turn, project=project["name"], app_awake=before[0], database_awake=before[1],
                 seconds=round(seconds, 3), error=wrong)
            print(f"round {turn}, {project['name']}: {seconds:.2f} s, before it the app was "
                  f"{'awake' if before[0] else 'asleep'} and the database {'awake' if before[1] else 'asleep'}"
                  f"{f'; failed: {wrong}' if wrong else ''}")
            # A visitor of the next project comes a moment later, not in the same second.
            time.sleep(3)


def report(out, memory, wanted, result):
    lines = [json.loads(line) for line in open(out) if line.strip()]
    made = [line for line in lines if line["kind"] == "made"]
    visits = [line for line in lines if line["kind"] == "visit"]
    refused = [line for line in lines if line["kind"] == "refused"]
    # Written by the machine once a second: when, the memory available, what all tmpfs hold (KiB).
    available = [int(line.split()[1]) for line in open(memory) if len(line.split()) == 3]
    killed = [line for line in drive.on_machine("journalctl", "--no-pager", "-k").splitlines()
              if "out of memory" in line.lower() or "oom-kill" in line.lower()]
    failed = [line for line in made + visits if line["error"]]
    reasons = []
    if len(made) + 1 < wanted:
        reasons.append(f"{len(made) + 1} projects instead of {wanted}: {refused[0]['why'] if refused else 'no reason'}")
    if failed:
        reasons.append(f"{len(failed)} first visits failed, the first ({failed[0]['project']}): {failed[0]['error']}")
    if killed:
        reasons.append(f"the kernel ended something for memory {len(killed)} times, first: {killed[0][:300]}")
    slept = [v["seconds"] for v in visits if not v["app_awake"] or not v["database_awake"]]
    ready = [v["seconds"] for v in visits if v["app_awake"] and v["database_awake"]]

    def of(seconds):
        if not seconds:
            return None
        return {"visits": len(seconds), "median_s": round(statistics.median(seconds), 2), "longest_s": round(max(seconds), 2)}

    answer = {"projects": len(made) + 1, "wanted": wanted, "ok": not reasons, "reasons": reasons,
              "asleep_before": of(slept), "awake_before": of(ready), "kills": len(killed),
              "lowest_available_mib": round(min(available) / 1024, 1) if available else None}
    json.dump(answer, open(result, "w"), indent=1)
    print(f"## {len(made) + 1} projects on one server, each with an app and a database\n")
    for reason in reasons:
        print(f"**Failed:** {reason}\n")
    print("| First visit to a project | visits | median | longest |\n| --- | ---: | ---: | ---: |")
    for name, got in (("app or database asleep", of(slept)), ("both awake", of(ready))):
        print(f"| {name} | {got['visits']} | {got['median_s']} s | {got['longest_s']} s |" if got else f"| {name} | 0 | | |")
    print(f"\nMemory available at the lowest: {answer['lowest_available_mib']} MiB. "
          f"Ended by the kernel for memory: {len(killed)}.")
    sys.exit(1 if reasons else 0)


def main():
    if len(sys.argv) == 5 and sys.argv[1] == "up":
        up(sys.argv[2], int(sys.argv[3]), sys.argv[4])
    elif len(sys.argv) == 5 and sys.argv[1] == "visit":
        visit(sys.argv[2], int(sys.argv[3]), sys.argv[4])
    elif len(sys.argv) == 6 and sys.argv[1] == "report":
        report(sys.argv[2], sys.argv[3], int(sys.argv[4]), sys.argv[5])
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
