#!/usr/bin/env python3
"""Backups of an app's disks on a server with 2 GB that is nearly full (apps.sh, `backups`; README.md beside this file).

    backups.py STATE.json OUT.jsonl DETAILS.json [database|memory]    does it, and writes a line for each part of it
    backups.py report DETAILS.json                                    the table, in Markdown

One app holds 1.2 GiB of memory and has 200,000 files (nearly_full.py). Somebody looks at its page ten times a second while
its disk is backed up, checked beside another backup, and brought back. Nobody may be ended for memory by that. Then the
app takes nearly all that is left for apps, first without a backup and then with one: now the kernel may end the backup, and
the agent the app that has taken it all, and nobody else; and both work again without a hand. At last a backup is ended in the
middle: the next one deletes what nobody needs of it, as it deletes the backups that are too old. And whatever is done, the
server never stands still for longer than the agent needs to see it and to end that.

With `database` the app has one too, on the Postgres that the server provides for its apps: a million rows, and one more each
second. Its dump and what brings it back run beside that Postgres, which nobody may end.

With `memory` the app only takes all the memory: six times, and once more beside a backup, up to the first time that
something is wrong.

env: as apps.py; SSH_KEY. The watcher (watch_memory.py) runs on the machine already and writes WATCHED there.
"""
import datetime
import json
import os
import re
import sys
import threading
import time
import urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "one-server")]
import apps  # noqa: E402 - the client of the store
import drive  # noqa: E402 - the gate's own client

HOLDS_MIB, LEFT_MIB, LEAVES_MIB = 1229, 270, 128
# And of what an app can still get, which is less since 0.2.0: hardly anything for anybody, but not so little that it has to
# end for it.
LEAVES_APPS_MIB = 48
QUIET_S = 60
# Measured in 0.1.0 with 200,000 files: the app stands still for 1.2 s, with a database for 2.5 s. The aim stays one second for both.
STILL_MS = 4000
# With no memory left at all the server reads its own programs from the disk again and again and does nothing else. The agent has
# to see that and to end somebody, or give back what nobody needs: within so many seconds.
STANDS_S = 20
# In these it may end the app, which holds more than was counted for it. Then its visits have no answer for a moment, which is
# said and does not count.
SHORT = "nearly no memory left"
MAY_END = (SHORT, f"a backup with {SHORT}", "the backup after that")
INTERRUPTED = "a backup that is ended in the middle, and the next one"
# Three times, as the kernel may be quicker than the agent. 0.1.0 and 0.1.1 took up to twenty minutes.
ALL_TAKEN, TIMES, ONLY_THAT, BACK_S = "an app takes all the memory", 3, 6, 300
# And what the server keeps for itself is taken by something beside Oxarium: no container is at a limit then.
THE_REST = f"{ALL_TAKEN} for apps, and a program beside them the rest"
# Runs on the machine. It takes a little at a time until everybody waits, and again when somebody has given something back.
# Once there is much again somebody has given way, and it goes, at the latest after so many seconds.
TAKES_S = 90
TAKES_THE_REST = '''
import sys, time

def look():
    about = {line.split(":")[0]: int(line.split()[1]) >> 10 for line in open("/proc/meminfo")}
    waited = int(open("/proc/pressure/memory").readline().rsplit("=", 1)[1]) / 1e6
    return about["MemAvailable"], about["MemAvailable"] - about["SReclaimable"], waited, time.time()

held, before = [], look()
least, last = before[0], before[3] + int(sys.argv[1])
while before[3] < last:
    time.sleep(0.05 if before[1] > 32 else 0.25)
    now = available, left, waited, at = look()
    least = min(least, available)
    if available > least + 500:
        break
    if left > 32:
        held.append(b"x" * (8 << 20))
    elif waited - before[2] < (at - before[3]) / 2:
        held.append(b"x" * (1 << 20))
    before = now
'''
# The first process of every container and service that goes on running, and what a container holds. A backup's come and go
# (before 0.2.0 they were among the others), and the storage ends by itself while nobody needs it.
RUNNING = '''
for group in /sys/fs/cgroup/oxarium/*/; do
  name=$(basename "$group")
  case $name in disks-*) continue ;; esac
  pid=$(find "$group" -name cgroup.procs -exec cat {} + | sort -n | head -n 1)
  [ -z "$pid" ] || echo "$name $pid $(cat "$group/memory.current")"
done
systemctl list-units --plain --no-legend --type=service --state=running "oxarium-*" "postgresql@*" | while read -r unit _; do
  [ "$unit" != oxarium-storage.service ] || continue
  [ "$(systemctl show -p Type --value "$unit")" = oneshot ] || echo "$unit $(systemctl show -p MainPID --value "$unit") 0"
done
'''
# What all containers together may hold ("max" before 0.2.0), what they hold, and of what: the kernel can take back what
# they have read from files, and the names of those.
TOGETHER = "cd /sys/fs/cgroup/oxarium && cat memory.high memory.current memory.stat"
# The programs of all backups that run, wherever the agent has put them.
END_BACKUPS = '''
for end in /sys/fs/cgroup/oxarium/disks-*/cgroup.kill /sys/fs/cgroup/oxarium-disks-*/cgroup.kill; do
  [ ! -e "$end" ] || echo 1 > "$end"
done
'''
# What is too old and could not be deleted is tried again the next night. The services say it in their journal, and nobody else does.
STAYED = "could not be deleted|were not deleted|next time again"
# The agent has ended an app for the others: as containerd could not start, or as nothing was left for anybody.
BY_THE_AGENT = ("had taken the server's memory", "this one is to end")
# Or since the app itself was at its limit, or above it.
AT_ITS_LIMIT = "app instance is out of memory"
# What it says, beside its warnings, on the way from an app that does not answer to one that does.
STEPS = ("health check failed", "containerd started", "app instance ready")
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
# Another app, which does nothing: whether it is still the same process.
BESIDE = '''
import http.server, json, time

began = time.time()


class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"began": began}).encode())

    def log_message(self, *_):
        pass


http.server.ThreadingHTTPServer(("", 8080), Page).serve_forever()
'''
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

    def __init__(self, url, every=0.1, wanted=""):
        self.url, self.every, self.wanted, self.seen, self.over = url, every, wanted, [], threading.Event()
        self.patience = 30
        self.thread = threading.Thread(target=self.look)

    def look(self):
        while not self.over.is_set():
            began = time.time()
            status, said = apps.Page().open(self.url, timeout=self.patience)
            self.seen.append((began, time.time() - began, status if self.wanted in said else 0))
            self.over.wait(self.every)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.over.set()
        self.thread.join()

    def answered(self):
        """Whether the last visit was."""
        return bool(self.seen) and self.seen[-1][2] == 200

    def unreached_s(self, since, to):
        """The longest time without an answer."""
        good = [at + took for at, took, status in self.seen if status == 200 and since <= at <= to]
        return round(max(b - a for a, b in zip([since, *good], [*good, to])), 1)


class App:
    """The one app, as its owner has it."""

    def __init__(self, me, project, url):
        self.me, self.path, self.url, self.busy = me, f"/v1/projects/{project['id']}/app", url, []

    def ask(self, what=""):
        for _ in range(90):  # after many ends it waits for up to a minute before it begins once more
            status, said = apps.Page().open(f"{self.url.rstrip('/')}/{what}", timeout=60)
            if status == 200:
                return json.loads(said)
            time.sleep(1)
        raise RuntimeError(f"the app does not answer: {status} {said[:200]}")

    def until(self, what, over, seconds=600):
        return drive.wait(what, lambda: (lambda state: over(state) and state)(self.ask()), seconds, 1)

    def holds(self, mib):
        """Told once more if the app was ended in between: a new process knows nothing of it."""
        told = None

        def over():
            nonlocal told
            state = self.ask()
            if state["began"] != told:
                told = self.ask(f"hold/{mib}")["began"]
                return False
            return state["held_mib"] == mib

        drive.wait(f"{mib} MiB", over, 600, 1)

    def take_all(self, mib):
        """Holds so much, and a little more after every answer, until it is ended and there again."""
        began, over = self.ask()["began"], time.monotonic() + 1800
        while time.monotonic() < over:
            status, said = apps.Page().open(self.url, timeout=10)
            if status == 200 and json.loads(said)["began"] != began:
                return
            if status == 200:
                apps.Page().open(f"{self.url.rstrip('/')}/hold/{mib}", timeout=10)
                mib += 8
            time.sleep(5)
        raise RuntimeError("nobody has ended the app within half an hour")

    def gives_way(self):
        """Holds what it holds until it is ended for a program that takes the rest, and there again."""
        began, over = self.ask()["began"], time.monotonic() + TAKES_S + 60
        drive.on_machine("systemd-run", "--quiet", "--collect", "--slice", "user", "--unit", "takes-the-rest",
                         "python3", "-I", "-B", "-c", TAKES_THE_REST, str(TAKES_S))
        while True:
            status, said = apps.Page().open(self.url, timeout=10)
            if status == 200 and json.loads(said)["began"] != began:
                return
            # While it starts again it may wait for minutes.
            if time.monotonic() > over + (0 if status == 200 else 1800):
                raise RuntimeError(f"nobody has given way to a program that took the rest of the memory for {TAKES_S} s")
            time.sleep(1)

    def write_some(self):
        """Always the same files."""
        self.ask("write/4")
        self.until("50,000 files", lambda state: state["to_write"] == 0)

    def digest(self):
        self.ask("digest")
        return self.until("the digest", lambda state: state["digest"])["digest"]

    def console(self, method):
        """The app's backups at the console. One that has no room says when to ask again: that is done, and noted."""
        for _ in range(100):
            try:
                return self.me.call(method, f"{self.path}/backups")
            except drive.Refused as refused:
                # Without a time it has given up in the middle: only a question may be asked again then.
                if refused.status != 503 or (refused.again is None and method != "GET"):
                    raise
                wait = refused.again or 1
            except (TimeoutError, urllib.error.URLError):
                # What it was told to do it may have begun: nobody says that twice.
                if method != "GET":
                    raise
                wait = 1
            self.busy.append(time.time())
            time.sleep(min(wait, 30))
        raise RuntimeError("the console was busy a hundred times")

    def backups(self):
        return self.console("GET")

    def backup(self, id):
        """How a backup ended."""
        def over():
            row = next(b for b in self.backups()["data"] if b["id"] == id)
            return row if row["state"] in ("done", "failed") else None

        row = drive.wait("the backup", over, 1800, 1)
        return {name: row[name] for name in ("id", "state", "problem", "problem_detail", "whole", "stood_still_ms", "files", "bytes", "new_bytes")}

    def begin(self):
        return self.console("POST")["id"]

    def back_up(self):
        return self.backup(self.begin())


def install(me, workspace, compose, projects, name="Nearly full"):
    """A registry that does not answer in time is asked again: nothing has begun then."""
    for more in (True, True, True, False):
        try:
            return apps.install(me, workspace, {"compose": compose}, name, projects)
        except RuntimeError as error:
            if projects or not more or "did not answer in time" not in f"{error}":
                raise
        time.sleep(20)


def stored(id):
    """How many objects with the content of this backup lie in the server's own storage."""
    return int(drive.on_machine("sh", "-c", 'find /var/lib/oxarium/storage/objects -path "*/packs~/$1~/*" -type f | wc -l', "sh", id))


def said_by_the_agent():
    """By its own clock: the journal gets a line late on a server without memory."""
    lines = drive.on_machine("journalctl", "--no-pager", "-o", "cat", "-u", "oxarium-node", timeout=60).splitlines()
    said = [json.loads(line) for line in lines if line.startswith("{")]
    return [
        (datetime.datetime.fromisoformat(one["timestamp"]).timestamp(), {name: one[name] for name in one if name not in ("timestamp", "level", "target")})
        for one in said if one["level"] == "WARN" or one["message"] in STEPS
    ]


def running():
    lines = drive.on_machine("sh", "-c", RUNNING, timeout=60).splitlines()
    return {name: (pid, int(held)) for name, pid, held in map(str.split, lines)}


def left_mib():
    """What the server has left."""
    return int(re.search(r"MemAvailable: *(\d+)", drive.on_machine("cat", "/proc/meminfo"))[1]) >> 10


def left_for_apps_mib():
    """What an app can still get: the server has it, and all containers together may have it."""
    high, now, *parts = drive.on_machine("sh", "-c", TOGETHER).splitlines()
    if high == "max":
        return left_mib()
    of = {name: int(value) for name, value in map(str.split, parts)}
    own = int(now) - of["file"] + of["shmem"] - of["slab_reclaimable"]
    return min(left_mib(), (int(high) - own) // MIB)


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
    if more == ("database",):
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
        app.write_some()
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

    def hold_nearly_all():
        app.holds(holds)
        most = holds + max(0, left_for_apps_mib() - LEAVES_APPS_MIB)
        # One that the agent ends for it is not told again: it would end again, and the fifth time it has to wait for minutes.
        told = app.ask(f"hold/{most}")["began"]
        app.until("all that it was told to hold", lambda state: state["held_mib"] == most or state["began"] != told)

    def no_memory():
        hold_nearly_all()
        quiet()

    def beside_no_memory():
        if app.ask()["held_mib"] < holds:
            hold_nearly_all()
        return app.back_up()

    def after():
        app.holds(holds)
        return app.back_up()

    def interrupted():
        app.write_some()
        begun = app.begin()
        # Of nearly seventy. The one large file comes first and fills eight; what follows is of the files written anew below.
        drive.wait("some of it in the storage", lambda: stored(begun) > 16, 300, 1)
        drive.on_machine("sh", "-c", END_BACKUPS)
        ended, left = app.backup(begun)["state"], stored(begun)
        if ended != "failed":
            raise RuntimeError(f"the backup was to be ended in the middle: {ended}, with {left} objects in the storage")
        # The next one goes on where this one was ended, and uses what still is as it was.
        app.write_some()
        made = app.back_up()
        deleted = left - stored(begun)
        if deleted < left - 9:
            raise RuntimeError(f"nobody needs what a backup left that was ended, and {deleted} of its {left} objects were deleted")
        return {**made, "left": left, "deleted": deleted}

    neighbour = []

    def all_taken(beside_a_backup=False, by_a_program_beside_them=False):
        app.holds(holds - 200)
        if not neighbour:
            there = []
            install(me, state["workspace"], FILE % json.dumps(BESIDE), there, "Beside it")
            neighbour.append(App(me, there[0], apps.address(me, there[0])))
        [other] = neighbour
        if beside_a_backup:
            app.write_some()
        was, ran, since = other.ask()["began"], running(), time.time()
        hungry = max(ran, key=lambda name: ran[name][1])
        begun = app.begin() if beside_a_backup else None
        # What the app was working on when it was ended has no answer for as long as the router waits for one. Whoever sits
        # there loads the page again.
        visitor.patience = 5
        # The console says so when its database answers too.
        with Visitor(other.url) as visits, Visitor(f"{drive.CONSOLE}/readyz", 1, "ok") as console:
            if by_a_program_beside_them:
                app.gives_way()
            else:
                app.take_all(app.ask()["held_mib"] + left_mib() - LEAVES_MIB)
            everybody = (visitor, visits, console)
            drive.wait("the app, the one beside it and the console", lambda: all(one.answered() for one in everybody), 1800, 1)
        to, runs = time.time(), running()
        others = sorted(name for name, (pid, _) in ran.items() if name != hungry and runs.get(name, (None,))[0] != pid)
        return {
            **(app.backup(begun) if begun else {}),
            "beside": {"unreached_s": visits.unreached_s(since, to), "same": other.ask()["began"] == was},
            "console": {"unreached_s": console.unreached_s(since, to)}, "others": others,
        }

    only_that = more == ("memory",)
    steps = [("nothing is done", quiet)]
    if not only_that:
        steps += [
            ("the first backup", first), ("a check beside a backup", beside), ("a night as any other", app.back_up),
            ("a restore", restore), *zip(MAY_END, (no_memory, beside_no_memory, after)), (INTERRUPTED, interrupted),
        ]
    if not more or only_that:
        steps += [(f"{ALL_TAKEN}, {n}", all_taken) for n in range(1, 1 + (ONLY_THAT if only_that else TIMES))]
        steps += [(f"{ALL_TAKEN} beside a backup", lambda: all_taken(beside_a_backup=True))]
    steps += [(THE_REST, lambda: all_taken(by_a_program_beside_them=True))]
    began, bad = {}, 0
    with Visitor(app.url) as visitor:
        for name, work in steps:
            part = {"name": name, "from": time.time()}
            try:
                part |= work() or {}
                began[name] = app.ask()["began"]
            except Exception as error:  # noqa: BLE001 - written down, the next part comes
                part["error"] = " ".join(f"{error}".split())[:1500]
            part["to"] = time.time()
            parts.append(part)
            print(f"{name}: {part['to'] - part['from']:.0f} s {part.get('error', '')}", flush=True)
            if only_that and (part.get("error") or part.get("others") or not part.get("beside", {"same": True})["same"]
                              or visitor.unreached_s(part["from"], part["to"]) > BACK_S):
                break   # What the machine says now is about this one.
    samples = [json.loads(line) for line in drive.on_machine("cat", WATCHED, timeout=120).splitlines()]
    kernel = drive.on_machine("journalctl", "--no-pager", "-k", "-o", "short-unix", timeout=60).splitlines()
    ended = [
        (float(line.split()[0]), "{}/{}".format(*re.search(r"task_memcg=([^,]*),task=([^,]*)", line).groups()))
        for line in kernel if "oom-kill:" in line and "task_memcg=" in line
    ]
    agent = said_by_the_agent()
    for part in parts:
        part["unreached_s"] = visitor.unreached_s(part["from"], part["to"])
        part["agent"] = [{"at": at, **what} for at, what in agent if part["from"] <= at <= part["to"]]
        look(part, samples, ended, visitor.seen, app.busy)
    # The app begins anew once, with the disks that came back, and whenever the agent had to end it.
    began = {name: at for name, at in began.items() if not name.startswith(ALL_TAKEN)}
    ends = sum(bool(ended_by_the_agent(part)) for part in parts if part["name"] in MAY_END)
    if len(set(began.values())) > 2 + ends or began.get("the first backup") != began.get("a night as any other"):
        parts[-1].setdefault("faults", []).append("the app has started again in between")
    journal = 'journalctl --no-pager -o cat -u "oxarium-*" | grep -cE "$1" || true'
    stayed = drive.on_machine("sh", "-c", journal, "sh", STAYED, timeout=60)
    if stayed != "0":
        parts[-1].setdefault("faults", []).append(f"the services say {stayed or '(no answer)'} times that something old could not be deleted")
    own = [s["groups"]["oxarium-node.service"] for s in samples if "oxarium-node.service" in s["groups"]]
    most = {f"agent_{of}_mib": round(max(one[name] for one in own) / MIB, 1) for of, name in (("most", "now"), ("names", "names"))}
    # Asked of the process: the pages of its file count for whoever has read that first, which was the installer.
    process = drive.on_machine("sh", "-c", "cat /proc/$(systemctl show -P MainPID oxarium-node)/smaps_rollup", timeout=60)
    kept = re.search(r"^Locked:\s+(\d+) kB$", process, re.M)
    most["agent_locked_mib"] = round(int(kept[1]) / 1024, 1) if kept else 0
    if not most["agent_locked_mib"]:
        parts[-1].setdefault("faults", []).append("the agent does not keep its own program in memory")
    with open(details_path, "w") as f:
        json.dump({"parts": parts, "before": samples[0], **most}, f, indent=1)
    with open(out_path, "a") as f:
        for part in parts:
            told = ("least_available_mib", "slowest_ms", "unreached_s", "left", "deleted", "said")
            said = {name: part[name] for name in told if part.get(name) not in (None, [])}
            row = {"test": f"backups on a nearly full server: {part['name']}", "ok": not part["faults"], "seconds": round(part["to"] - part["from"], 1), **said}
            if part["faults"]:
                row["error"] = "; ".join(part["faults"])
                bad += 1
            f.write(json.dumps(row) + "\n")
            print(apps.line(row) + "".join(f"; said, not counted: {word}" for word in part.get("said", [])), flush=True)
    return bad


def took_it_all(at, samples):
    """Who held the most memory then."""
    groups = [s for s in samples if s["at"] <= at][-1]["groups"]
    return max(groups, key=lambda id: groups[id]["now"])


def ended_by_the_agent(part):
    """When, and whom."""
    ends = (one for one in part["agent"] if any(words in one["message"] for words in BY_THE_AGENT))
    return [(one["at"], one.get("instance") or one["container"]) for one in ends]


def stood_still_s(samples):
    """For how long at most the server stood still: some program waited for memory more than half of the time, five seconds
    at a time. A server that works waits for a fifth of it at the most."""
    longest, since, until, first = 0.0, 0.0, 0.0, 0
    for n, now in enumerate(samples):
        while first + 1 < n and now["at"] - samples[first + 1]["at"] >= 5:
            first += 1
        then = samples[first]
        seconds = now["at"] - then["at"]
        if seconds < 5 or now["stalled"][0] - then["stalled"][0] <= seconds / 2 * 1e6:
            continue
        if then["at"] > until:
            since = then["at"]
        until = now["at"]
        longest = max(longest, until - since)
    return round(longest, 1)


def look(part, samples, ended, seen, busy):
    """What the machine and the visitor say of one part."""
    name, during = part["name"], [s for s in samples if part["from"] <= s["at"] <= part["to"]]
    helpers = [[group for id, group in s["groups"].items() if id.startswith("disks-")] for s in during]
    asked = sorted((took, status) for at, took, status in seen if part["from"] <= at <= part["to"])
    good = [took * 1000 for took, status in asked if status == 200]
    if not during or not good:
        part["faults"] = [part.get("error") or "nobody has watched, or the app has answered nobody"]
        return
    part["said"] = []
    whom = [(at, who) for at, who in ended if part["from"] <= at <= part["to"] + 1]
    names = ", ".join(who for _, who in whom)
    waited = [(during[-1]["stalled"][n] - during[0]["stalled"][n]) / 1e6 / (during[-1]["at"] - during[0]["at"]) for n in (0, 1)]
    part |= {
        "least_available_mib": round(min(s["available"] for s in during) / MIB),
        "helpers_at_once": max(map(len, helpers)),
        "helper_most_mib": round(max((sum(h["now"] for h in at) for at in helpers), default=0) / MIB),
        "helper_own_mib": round(max((sum(h["anon"] for h in at) for at in helpers), default=0) / MIB, 1),
        "waited_for_memory": [round(share * 100, 1) for share in waited], "stood_still_s": stood_still_s(during),
        "asked": len(asked), "no_answer": len(asked) - len(good),
        "typical_ms": round(good[len(good) // 2]), "slow_ms": round(good[len(good) * 95 // 100]), "slowest_ms": round(good[-1]),
        "ended": [who for _, who in whom],
    }
    faults = [part["error"]] if "error" in part else []
    if part["stood_still_s"] > STANDS_S:
        faults.append(f"the server stood still for {part['stood_still_s']} s")
    # An app that has taken the memory is ended, by the agent if the kernel does not, and is back soon after.
    taken = name.startswith(ALL_TAKEN) or (name in MAY_END and ended_by_the_agent(part))
    short = name.endswith(SHORT)
    # What makes a dump of the app's database belongs to the backup, and the Postgres beside it does not.
    others = [
        who for at, who in whom
        if "disks-" not in who and who.rsplit("/", 1)[-1] not in ("pg_dump", "pg_restore") and who.split("/")[-2] != took_it_all(at, samples)
    ]
    wrong = [who for at, who in ended_by_the_agent(part) if who not in took_it_all(at, samples)]
    if wrong:
        faults.append(f"the agent has ended {', '.join(wrong)}, and another one had taken it all")
    if whom:
        only_the_backup = short and all("disks-" in who for _, who in whom)
        (part["said"] if only_the_backup or (taken and not others) else faults).append(f"the kernel has ended {names}")
    often = sum(part["from"] <= at <= part["to"] for at in busy)
    if often:
        (part["said"] if taken else faults).append(f"the console was busy {often} times")
    if part.get("state", "done") != "done":
        # The kernel ends a backup before it ends an app.
        (part["said"] if short or taken else faults).append(f"the backup {part['state']}: {part['problem']} {part['problem_detail'] or ''}".strip())
    if part["no_answer"] and name != "a restore":
        (part["said"] if taken else faults).append(f"{part['no_answer']} of {len(asked)} visits had no answer")
    if taken:
        if part["unreached_s"] > BACK_S:
            faults.append(f"nobody reached the app for {part['unreached_s']} s")
        if not part.get("beside", {"same": True})["same"]:
            faults.append("the app beside it was started again")
        if part.get("others"):
            faults.append(f"not the same process any more: {', '.join(part['others'])}")
    if name == "a check beside a backup" and (part["helpers_at_once"] < 2 or not part.get("check", {}).get("ok")):
        faults.append(f"at most {part['helpers_at_once']} at once, the check says {part.get('check')}")
    if name == "a night as any other" and (part.get("stood_still_ms") or 0) >= STILL_MS:
        faults.append(f"the app stood still for {part['stood_still_ms']} ms")
    part["faults"] = faults


def report(details_path):
    said = json.load(open(details_path))
    print("### Backups on a nearly full server with 2 GB\n")
    print("| | Time | Memory left, at the least | The backup's containers, at the most | of that their own | Programs waited for memory: some, all, and most of the time for at most | The page: typical, 95 %, slowest | Without an answer | for at most | The app stood still | Sent | Ended |")
    print("| --- | ---: | ---: | ---: | ---: | --- | --- | ---: | ---: | ---: | ---: | --- |")
    for p in (p for p in said["parts"] if "waited_for_memory" in p):
        some, full = p["waited_for_memory"]
        still, sent = p.get("stood_still_ms"), p.get("new_bytes")
        cells = [
            p["name"], f"{p['to'] - p['from']:.0f} s", f"{p['least_available_mib']} MiB", f"{p['helper_most_mib']} MiB" if p["helpers_at_once"] else "",
            f"{p['helper_own_mib']} MiB" if p["helpers_at_once"] else "", f"{some} %, {full} %, {p['stood_still_s']} s", f"{p['typical_ms']}, {p['slow_ms']}, {p['slowest_ms']} ms",
            f"{p['no_answer']} of {p['asked']}", f"{p['unreached_s']} s", "" if still is None else f"{still} ms", "" if sent is None else f"{sent / MIB:.1f} MiB",
            ", ".join([who.removeprefix("/oxarium/").removeprefix("/oxarium-") for who in p["ended"]] + ["by the agent"] * bool(ended_by_the_agent(p))
                      + ["by the agent, at its limit"] * any(AT_ITS_LIMIT in one["message"] for one in p["agent"])) or "nobody",
        ]
        print("| " + " | ".join(cells) + " |")
    if "agent_most_mib" in said:
        print("\nThe agent itself had at most {agent_most_mib} MiB, with at most {agent_names_mib} MiB of names of files, and keeps "
              "{agent_locked_mib} MiB of its program in memory.".format(**said))
    for p in (p for p in said["parts"] if "console" in p):
        print(f"\n{p['name']}: the app beside it gave no answer for at most {p['beside']['unreached_s']} s, the console for {p['console']['unreached_s']} s")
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
