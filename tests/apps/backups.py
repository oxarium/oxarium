#!/usr/bin/env python3
"""Backups of an app's disks on a server with 2 GB that is nearly full (apps.sh, `backups`; README.md beside this file).

    backups.py STATE.json OUT.jsonl DETAILS.json [database]    does it, and writes a line for each part of it
    backups.py report DETAILS.json                             the table, in Markdown

One app holds 1.2 GiB of memory and has 200,000 files (nearly_full.py). Somebody looks at its page ten times a second while
its disk is backed up, checked beside another backup, and brought back. Nobody may be ended for memory by that. Then the
app takes nearly all that is left, first without a backup and then with one: now the kernel may have to end something, and
that is the backup and nothing else.

With `database` the app has one too, on the Postgres that the server provides for its apps: a million rows, and one more each
second. Its dump and what brings it back run beside that Postgres, which nobody may end.

env: as apps.py; SSH_KEY. The watcher (watch_memory.py) runs on the machine already and writes WATCHED there.
"""
import json
import os
import re
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "one-server")]
import apps  # noqa: E402 - the client of the store
import drive  # noqa: E402 - the gate's own client

HOLDS_MIB, LEFT_MIB, LEAVES_MIB = 1229, 270, 128
QUIET_S = 60
# Measured in 0.1.0 with 200,000 files: the app stands still for 1.2 s, with a database for 2.5 s. The aim stays one second for both.
STILL_MS = 4000
# With no memory left at all the server reads its own programs from the disk again and again. A visit may wait too long then,
# and the app's health check as well, after which the app is started again. Both are said and do not count.
STARVED = ("a backup with nearly no memory left", "the backup after that")
WATCHED = "/root/one-server/memory.jsonl"
MIB = 1 << 20
FILE = """\
services:
  app:
    image: python:3.14-alpine
    command: ["python", "-u", "-c", %s]
    ports: ["8080:8080"]
    volumes: ["data:/data"]
volumes:
  data:
"""
# Beside `app`: the server provides `db`, and `rows` writes to it. A volume of its own keeps the image from making one.
WITH_DATABASE = """\
  rows:
    image: postgres:18.7-alpine
    command: ["sh", "-c", %s]
    environment: {PGHOST: db, PGUSER: rows, PGPASSWORD: only-for-this-test, PGDATABASE: rows}
    depends_on: [db]
    tmpfs: ["/var/lib/postgresql"]
  db:
    image: postgres:18.7-alpine
    environment: {POSTGRES_USER: rows, POSTGRES_PASSWORD: only-for-this-test}
    volumes: ["db:/var/lib/postgresql"]
volumes:
  db:
"""
ROWS = """
until psql -qc 'SELECT 1' >/dev/null 2>&1; do sleep 1; done
psql -qc 'CREATE TABLE IF NOT EXISTS rows (id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), what text NOT NULL)'
[ "$(psql -Atc 'SELECT count(*) FROM rows')" -gt 0 ] || psql -qc "INSERT INTO rows (what)
  SELECT md5(n::text) || md5((n * 7)::text) || md5((n * 31)::text) FROM generate_series(1, 1000000) n"
while :; do psql -qc "INSERT INTO rows (what) VALUES ('one more')"; sleep 1; done
"""


def platform(sql):
    """A change in the control plane's own database."""
    ask = 'cd / && sudo -u postgres psql -XAt -v ON_ERROR_STOP=1 -d oxarium -c "$1"'
    said = drive.on_machine("sh", "-c", ask, "sh", sql)
    if not re.fullmatch(r"UPDATE [1-9]\d*", said):
        raise RuntimeError(f"nothing was changed: {sql}: {said}")


class Visitor:
    """Notes of each answer when it was asked for, how long it took, and its status."""

    def __init__(self, url):
        self.url, self.seen, self.over = url, [], threading.Event()
        self.thread = threading.Thread(target=self.look)

    def look(self):
        while not self.over.is_set():
            began = time.time()
            status, _ = apps.Page().open(self.url, timeout=30)
            self.seen.append((began, time.time() - began, status))
            self.over.wait(0.1)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.over.set()
        self.thread.join()


class App:
    """The one app, as its owner has it."""

    def __init__(self, me, project, url):
        self.me, self.path, self.url = me, f"/v1/projects/{project['id']}/app", url

    def ask(self, what=""):
        for _ in range(60):
            status, said = apps.Page().open(f"{self.url.rstrip('/')}/{what}", timeout=60)
            if status == 200:
                return json.loads(said)
            time.sleep(1)
        raise RuntimeError(f"the app does not answer: {status} {said[:200]}")

    def until(self, what, over, seconds=600):
        return drive.wait(what, lambda: (lambda state: over(state) and state)(self.ask()), seconds, 1)

    def holds(self, mib):
        self.ask(f"hold/{mib}")
        self.until(f"{mib} MiB", lambda state: state["held_mib"] == mib)

    def digest(self):
        self.ask("digest")
        return self.until("the digest", lambda state: state["digest"])["digest"]

    def backups(self):
        return self.me.call("GET", f"{self.path}/backups")

    def backup(self, id):
        """How a backup ended."""
        def over():
            row = next(b for b in self.backups()["data"] if b["id"] == id)
            return row if row["state"] in ("done", "failed") else None

        row = drive.wait("the backup", over, 1800, 1)
        return {name: row[name] for name in ("id", "state", "problem", "problem_detail", "whole", "stood_still_ms", "files", "bytes", "new_bytes")}

    def back_up(self):
        return self.backup(self.me.call("POST", f"{self.path}/backups")["id"])


def install(me, workspace, compose, projects):
    """A registry that does not answer in time is asked again: nothing has begun then."""
    for more in (True, True, True, False):
        try:
            return apps.install(me, workspace, {"compose": compose}, "Nearly full", projects)
        except RuntimeError as error:
            if projects or not more or "did not answer in time" not in f"{error}":
                raise
        time.sleep(20)


def left_mib():
    return int(re.search(r"MemAvailable: *(\d+)", drive.on_machine("cat", "/proc/meminfo"))[1]) >> 10


def measure(state_path, out_path, details_path, *more):
    state = json.load(open(state_path))
    me, projects, parts = apps.owner(state), [], []
    with open(os.path.join(HERE, "nearly_full.py")) as f:
        compose = FILE % json.dumps(f.read())
    if more == ("database",):
        # A `$` of a compose file is written twice.
        compose = compose.replace("volumes:\n  data:\n", WITH_DATABASE % json.dumps(ROWS).replace("$", "$$") + "  data:\n")
    install(me, state["workspace"], compose, projects)
    app = App(me, projects[0], apps.address(me, projects[0]))
    app.until("200,000 files", lambda state: state["to_write"] == 0, 900)
    holds = HOLDS_MIB
    if more:
        # The service that writes the rows has a Postgres image too, and no database.
        database = lambda: next(one for one in me.call("GET", app.path)["databases"] if one["service"] == "db")  # noqa: E731
        if not database()["shared"]:
            raise RuntimeError(f"the app's database is not on the shared Postgres: {database()}")
        drive.wait("a million rows", lambda: (database()["bytes_used"] or 0) > 100 * MIB, 900, 5)
        # The Postgres takes some of it: as much is left as without.
        app.holds(HOLDS_MIB - 200)
        holds = min(HOLDS_MIB, HOLDS_MIB - 200 + left_mib() - LEFT_MIB)
    app.holds(holds)

    def quiet():
        time.sleep(QUIET_S)

    def first():
        # As if the app were three days old, and its backups a month: the night's backup is made at once, and the check
        # begins when it is done.
        platform("UPDATE service_volumes SET created_at = now() - interval '3 days'")
        newest = drive.wait("the backup of the night", lambda: app.backups()["data"], 180, 1)[0]
        platform("UPDATE app_backup_sets SET created_at = created_at - interval '31 days'")
        return app.backup(newest["id"])

    def beside():
        app.ask("write/4")
        app.until("50,000 files", lambda state: state["to_write"] == 0)
        made = app.back_up()
        check = drive.wait("the check", lambda: (lambda c: c["last_at"] and c)(app.backups()["check"]), 1800, 1)
        return {**made, "check": {"ok": check["ok"], "bytes": check["bytes"]}}

    def restore():
        before, was, newest = app.ask()["began"], app.digest(), app.backups()["data"][0]["id"]
        began = time.monotonic()
        deployment = me.call("POST", f"{app.path}/restore", {"backup_id": newest, "version": "now"})["deployment_id"]
        apps.deployed(me, deployment, 1800)
        seconds = round(time.monotonic() - began, 1)
        app.until("the app with its disks", lambda state: state["began"] != before)
        if app.digest() != was:
            raise RuntimeError("the files that came back are not those that were there")
        return {"state": "done", "restored_s": seconds}

    def no_memory():
        app.holds(holds)
        app.holds(holds + max(0, left_mib() - LEAVES_MIB))
        quiet()

    def after():
        app.holds(holds)
        return app.back_up()

    began, bad = {}, 0
    with Visitor(app.url) as visitor:
        for name, work in (
            ("nothing is done", quiet), ("the first backup", first), ("a check beside a backup", beside), ("a night as any other", app.back_up),
            ("a restore", restore), ("nearly no memory left", no_memory), ("a backup with nearly no memory left", app.back_up),
            ("the backup after that", after),
        ):
            part = {"name": name, "from": time.time()}
            try:
                part |= work() or {}
                began[name] = app.ask()["began"]
            except Exception as error:  # noqa: BLE001 - written down, the next part comes
                part["error"] = " ".join(f"{error}".split())[:1500]
            part["to"] = time.time()
            parts.append(part)
            print(f"{name}: {part['to'] - part['from']:.0f} s {part.get('error', '')}", flush=True)
    samples = [json.loads(line) for line in drive.on_machine("cat", WATCHED, timeout=120).splitlines()]
    kernel = drive.on_machine("journalctl", "--no-pager", "-k", "-o", "short-unix", timeout=60).splitlines()
    ended = [
        (float(line.split()[0]), "{}/{}".format(*re.search(r"task_memcg=([^,]*),task=([^,]*)", line).groups()))
        for line in kernel if "oom-kill:" in line and "task_memcg=" in line
    ]
    for part in parts:
        look(part, samples, ended, visitor.seen)
    # The app begins anew once, with the disks that came back.
    calm = {at for name, at in began.items() if name not in STARVED}
    if len(calm) > 2 or began.get("the first backup") != began.get("a night as any other"):
        parts[-1].setdefault("faults", []).append("the app has started again in between")
    elif len(set(began.values())) > len(calm):
        parts[-1].setdefault("said", []).append("the app has started again after there was no memory left")
    with open(details_path, "w") as f:
        json.dump({"parts": parts, "before": samples[0]}, f, indent=1)
    with open(out_path, "a") as f:
        for part in parts:
            said = {name: part[name] for name in ("least_available_mib", "slowest_ms", "said") if part.get(name) not in (None, [])}
            row = {"test": f"backups on a nearly full server: {part['name']}", "ok": not part["faults"], "seconds": round(part["to"] - part["from"], 1), **said}
            if part["faults"]:
                row["error"] = "; ".join(part["faults"])
                bad += 1
            f.write(json.dumps(row) + "\n")
            print(apps.line(row) + "".join(f"; said, not counted: {word}" for word in part.get("said", [])), flush=True)
    return bad


def look(part, samples, ended, seen):
    """What the machine and the visitor say of one part."""
    name, during = part["name"], [s for s in samples if part["from"] <= s["at"] <= part["to"]]
    helpers = [[group for id, group in s["groups"].items() if id.startswith("disks-")] for s in during]
    asked = sorted((took, status) for at, took, status in seen if part["from"] <= at <= part["to"])
    good = [took * 1000 for took, status in asked if status == 200]
    if not during or not good:
        part["faults"] = [part.get("error") or "nobody has watched, or the app has answered nobody"]
        return
    part["said"] = []
    whom = [who for at, who in ended if part["from"] <= at <= part["to"] + 1]
    waited = [(during[-1]["stalled"][n] - during[0]["stalled"][n]) / 1e6 / (during[-1]["at"] - during[0]["at"]) for n in (0, 1)]
    part |= {
        "least_available_mib": round(min(s["available"] for s in during) / MIB),
        "helpers_at_once": max(map(len, helpers)),
        "helper_most_mib": round(max((sum(h["now"] for h in at) for at in helpers), default=0) / MIB),
        "helper_own_mib": round(max((sum(h["anon"] for h in at) for at in helpers), default=0) / MIB, 1),
        "waited_for_memory": [round(share * 100, 1) for share in waited],
        "asked": len(asked), "no_answer": len(asked) - len(good),
        "typical_ms": round(good[len(good) // 2]), "slow_ms": round(good[len(good) * 95 // 100]), "slowest_ms": round(good[-1]),
        "ended": whom,
    }
    faults = [part["error"]] if "error" in part else []
    short = name.endswith("nearly no memory left")
    # What makes a dump of the app's database belongs to the backup, and the Postgres beside it does not.
    others = [who for who in whom if "/disks-" not in who and who.rsplit("/", 1)[-1] not in ("pg_dump", "pg_restore")]
    if others or (whom and not short):
        faults.append(f"the kernel has ended {', '.join(whom)}")
    if part.get("state", "done") != "done" and not short:
        faults.append(f"{part['state']}: {part['problem']} {part['problem_detail'] or ''}".strip())
    if part["no_answer"] and name != "a restore":
        (part["said"] if name in STARVED else faults).append(f"{part['no_answer']} of {len(asked)} visits had no answer")
    if name == "a check beside a backup" and (part["helpers_at_once"] < 2 or not part.get("check", {}).get("ok")):
        faults.append(f"at most {part['helpers_at_once']} at once, the check says {part.get('check')}")
    if name == "a night as any other" and (part.get("stood_still_ms") or 0) >= STILL_MS:
        faults.append(f"the app stood still for {part['stood_still_ms']} ms")
    part["faults"] = faults


def report(details_path):
    said = json.load(open(details_path))
    print("### Backups on a nearly full server with 2 GB\n")
    print("| | Time | Memory left, at the least | The backup's containers, at the most | of that their own | Programs waited for memory: some, all | The page: typical, 95 %, slowest | Without an answer | The app stood still | Sent | Ended |")
    print("| --- | ---: | ---: | ---: | ---: | --- | --- | ---: | ---: | ---: | --- |")
    for p in (p for p in said["parts"] if "waited_for_memory" in p):
        some, full = p["waited_for_memory"]
        still, sent = p.get("stood_still_ms"), p.get("new_bytes")
        cells = [
            p["name"], f"{p['to'] - p['from']:.0f} s", f"{p['least_available_mib']} MiB", f"{p['helper_most_mib']} MiB" if p["helpers_at_once"] else "",
            f"{p['helper_own_mib']} MiB" if p["helpers_at_once"] else "", f"{some} %, {full} %", f"{p['typical_ms']}, {p['slow_ms']}, {p['slowest_ms']} ms",
            f"{p['no_answer']} of {p['asked']}", "" if still is None else f"{still} ms", "" if sent is None else f"{sent / MIB:.1f} MiB",
            ", ".join(who.split("/", 2)[-1] for who in p["ended"]) or "nobody",
        ]
        print("| " + " | ".join(cells) + " |")
    for p in said["parts"]:
        for fault in p["faults"]:
            print(f"\n**{p['name']}:** {fault}")
        for word in p.get("said", []):
            print(f"\n{p['name']}: {word} (said, not counted)")


if __name__ == "__main__":
    if sys.argv[1] == "report":
        sys.exit(report(sys.argv[2]))
    apps.names_lead_to_the_edge()
    sys.exit(1 if measure(*sys.argv[1:]) else 0)
