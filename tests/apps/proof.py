#!/usr/bin/env python3
"""Large files into apps that may use 256 MiB, on a server with 2 GB, and whether everybody else still answers.

    proof.py STATE.json OUT.jsonl COMPOSE_DIR AGENT

Forgejo and Nextcloud are there, made by the agent that is tried. Each is sent 300 MB: ROUNDS times in a new container, and
as often in one that was started again just before. Meanwhile somebody asks the other one, the console and the app itself,
twice a second. Then an app that takes more and more memory, fast and slowly, and the same visitors.

It ends red when a part was not measured, a file did not arrive, somebody got no answer, or an app that takes more and more
was not ended for it.
"""
import collections
import concurrent.futures
import http.client
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "one-server")]
import apps  # noqa: E402
import drive  # noqa: E402
import large_files  # noqa: E402
from large_files import on_server  # noqa: E402

ROUNDS = int(os.environ.get("ROUNDS") or 5)
PAGE = {"forgejo": "/api/healthz", "nextcloud": "/status.php"}

# Four times a second, what the kernel says of these containers.
WATCH = r"""
import glob, json, os, sys, time
ids, stop, seen, began = sys.argv[1:], "/run/look-over", {}, time.time()
KEEPS = ("anon", "shmem", "slab_unreclaimable", "kernel_stack", "pagetables", "percpu", "sock")
def read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""
def pairs(text):
    return {l.split()[0]: int(l.split()[1]) for l in text.splitlines() if len(l.split()) == 2 and l.split()[1].isdigit()}
while not os.path.exists(stop) and time.time() < began + 1200:
    for folder in glob.glob("/sys/fs/cgroup/oxarium/i-*"):
        if any(id in folder for id in ids):
            stat = pairs(read(folder + "/memory.stat"))
            high = read(folder + "/memory.high").strip()
            if stat:
                seen.setdefault(os.path.basename(folder), []).append((
                    round(time.time() - began, 2), sum(stat.get(k, 0) for k in KEEPS) >> 20, (stat.get("file", 0) - stat.get("shmem", 0)) >> 20,
                    int(high) >> 20 if high.isdigit() else high, stat.get("workingset_refault_file", 0)))
    time.sleep(0.25)
os.remove(stop)
print(json.dumps(seen))
"""

# It takes so many mebibytes a second when somebody asks for /take/<that many>.
TAKES = '''
import http.server, json, os, threading, time

held, state = [], {"began": time.time(), "held_mib": 0}


def take(rate):
    while True:
        held.append(bytearray(os.urandom(4096)) * 256)
        state["held_mib"] = len(held)
        time.sleep(1 / rate)


class Page(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        what, _, n = self.path.strip("/").partition("/")
        if what == "take":
            threading.Thread(target=take, args=(float(n),), daemon=True).start()
        if what == "end":
            threading.Timer(0.5, os._exit, (1,)).start()
        body = json.dumps(state).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.do_GET()

    def log_message(self, *_):
        pass


http.server.ThreadingHTTPServer(("", 8080), Page).serve_forever()
'''
FILE = """\
services:
  app:
    image: python:3.14-alpine
    mem_limit: 128m
    command: ["python", "-u", "-c", %s]
    ports: ["8080:8080"]
"""


def ask(host, method, path, body=None, headers=None, timeout=300):
    c = http.client.HTTPSConnection(host, 443, timeout=timeout, context=drive.tls())
    try:
        try:
            c.request(method, path, body=body, headers=headers or {})
        except OSError as error:
            if c.sock is None:
                raise
            # Who answers before it has all of a body may close the connection then. It has said why.
            try:
                r = c.getresponse()
            except (OSError, http.client.HTTPException):
                raise error from None
        else:
            r = c.getresponse()
        return r.status, r.read(1 << 20).decode(errors="replace"), {name.lower(): value for name, value in r.getheaders()}
    finally:
        c.close()


def at_once(many, what):
    with concurrent.futures.ThreadPoolExecutor(many) as pool:
        return [one.result() for one in [pool.submit(what) for _ in range(many)]]


def address_of(instance):
    """Where the containers of an instance are, as the agent said when it made them."""
    for line in reversed(on_server(f"journalctl -u oxarium-node --no-pager -o cat | grep {instance} || true").splitlines()):
        if '"address"' in line and '"creating app instance"' in line:
            return json.loads(line)["address"]
    raise RuntimeError(f"no address of {instance}")


def kept(address):
    """The connections that the web router has to an app: their ports."""
    ports = set()
    for line in on_server(f"ss -tnpH state established dst {address}").splitlines():
        fields = line.split()
        there = [n for n, field in enumerate(fields) if field.startswith(f"{address}:")]
        if there and "http-ro" in line:
            ports.add(fields[there[0] - 1].rsplit(":", 1)[1])
    return ports


def after_its_end(host, page, instance, end, back):
    """How many of the router's connections to an app outlive the app, and what eight people read who send it a form at the
    same time when it is back. Until the last of those connections is gone."""
    address = address_of(instance)
    at_once(6, lambda: ask(host, "GET", page))
    old = kept(address)
    end()
    at_end = old & kept(address)
    back()
    still = old & kept(address)
    form = {"Content-Type": "application/x-www-form-urlencoded"}
    said = at_once(8, lambda: ask(host, "POST", page, "a=1", form))
    forms = collections.Counter(headers.get("x-oxarium-error") or f"the app: {status}" for status, _, headers in said)
    began = time.monotonic()
    drive.wait("the old connections are gone", lambda: not old & kept(address), 90, 1)
    return {"kept": len(old), "kept_at_its_end": len(at_end), "kept_when_back": len(still), "forms": forms,
            "gone_after_s": round(time.monotonic() - began)}


class App(large_files.App):
    def ask(self, method, path, body=None, headers=None, timeout=300):
        return ask(self.host, method, path, body, headers, timeout)

    def main(self):
        """The container that people use."""
        return self.services()[self.slug]["instances"][0]

    def there(self):
        try:
            return self.ask("GET", PAGE[self.slug], timeout=5)[0] == 200
        except (OSError, http.client.HTTPException):
            return False

    def anew(self, turn):
        """In a new container, which has a variable more."""
        compose = re.sub(r"^(    environment:.*)$", rf'\1\n      TURN: "{turn}"', self.compose, count=1, flags=re.M)
        apps.update(self.me, self.project, {"compose": compose, "settings": self.settings})
        drive.wait("its page", self.there, 300, 1)

    def again(self, _):
        """The same container, started again: its processes end, and the agent sees to it, after a minute the fifth time."""
        was = self.main()

        def end():
            on_server(f"for one in /sys/fs/cgroup/oxarium/i-{was['id']}-g*; do echo 1 > $one/cgroup.kill; done")

        def back():
            drive.wait("another start", lambda: (now := self.main())["id"] == was["id"] and now["restarts"] > was["restarts"], 300, 1)
            drive.wait("its page", self.there, 300, 1)

        return after_its_end(self.host, PAGE[self.slug], was["id"], end, back)


class Visits(threading.Thread):
    """Somebody who asks twice a second."""

    def __init__(self, who, ask):
        super().__init__(daemon=True)
        self.who, self.ask, self.took, self.bad, self.stop = who, ask, [], [], False
        self.start()

    def run(self):
        while not self.stop:
            began = time.monotonic()
            try:
                status = self.ask()
            except (OSError, http.client.HTTPException) as error:
                status = type(error).__name__
            took = time.monotonic() - began
            (self.took if status == 200 else self.bad).append(took if status == 200 else f"{status} after {took:.1f} s")
            time.sleep(max(0.0, 0.5 - took))

    def over(self):
        self.stop = True
        self.join(30)
        took = sorted(self.took)
        ms = lambda at: round(took[min(len(took) - 1, int(len(took) * at))] * 1000) if took else None  # noqa: E731
        return {"answers": len(took), "p50_ms": ms(0.5), "p95_ms": ms(0.95), "slowest_ms": ms(1), "none": self.bad[:9], "none_count": len(self.bad)}


class Watch(threading.Thread):
    def __init__(self, ids):
        super().__init__(daemon=True)
        self.ids, self.said = ids, ""
        on_server("rm -f /run/look-over")
        self.start()

    def run(self):
        self.said = drive.on_machine("python3", "-c", WATCH, *self.ids, timeout=1300)

    def over(self, last=0):
        """Of each container: the most that it kept itself and of files, its room as it changed, and pages read again; and
        the `last` looks before it kept most itself, with their times."""
        on_server("touch /run/look-over")
        self.join(60)
        out = {}
        for name, seen in json.loads(self.said or "{}").items():
            rates = [(b[4] - a[4]) / max(0.01, b[0] - a[0]) for a, b in zip(seen, seen[1:])]
            highs = [seen[0]] + [b for a, b in zip(seen, seen[1:]) if a[3] != b[3]]
            most = max(range(len(seen)), key=lambda n: seen[n][1])
            out[name[-16:]] = {
                "own_mib": max(s[1] for s in seen), "files_mib": max(s[2] for s in seen), "high_mib": [[s[0], s[3]] for s in highs][:12],
                "again_per_s": round(max(rates, default=0)), "seconds_of_it": round(sum(0.25 for rate in rates if rate >= 1000), 1),
                **({"toward_its_most": [s[:3] for s in seen[max(0, most + 1 - last):most + 1]]} if last else {}),
            }
        return out


def console():
    c = http.client.HTTPSConnection(os.environ["CONSOLE"], 443, timeout=10, context=drive.tls())
    try:
        c.request("GET", "/healthz")
        return c.getresponse().status
    finally:
        c.close()


def agent_said(began):
    lines = on_server(f"journalctl -u oxarium-node --no-pager -o cat --since @{began:.0f}").splitlines()
    said = []
    for line in lines:
        try:
            line = json.loads(line)
        except ValueError:
            continue
        if re.search(r"memory|room|restart|exited|killed|unwell", line.get("message", "")):
            said.append(f"{line['timestamp'][11:23]} {line['message']}" + (f" ({line['mib']} MiB)" if "mib" in line else ""))
    return said[:12]


def upload(out, app, other, way, n, connections):
    began, before = time.time(), app.restarts()
    watch = Watch([i["id"] for s in app.services().values() for i in s["instances"]])
    visits = [
        Visits("the app beside it", lambda: other.ask("GET", PAGE[other.slug], timeout=10)[0]), Visits("the console", console),
        Visits("the app itself", lambda: app.ask("GET", PAGE[app.slug], timeout=10)[0]),
    ]
    time.sleep(2)
    started = time.monotonic()
    try:
        status, said = app.upload(f"{way.replace(' ', '-')}-{n}-{int(began)}.zip")
    except (OSError, http.client.HTTPException) as error:
        status, said = 0, f"{type(error).__name__} {error}"
    took = time.monotonic() - started
    time.sleep(3)
    of = {visit.who: visit.over() for visit in visits}
    out.say(what=f"upload {app.slug}", way=way, n=n, status=status, seconds=round(took, 1), restarts=app.restarts() - before, killed=large_files.killed(began),
            memory=watch.over(), visits=of, agent=agent_said(began), said="" if status in (200, 201, 204) else said[:200],
            connections=connections)


def leak(out, me, project, there, rate, n):
    url, page = apps.address(me, project), apps.Page()

    def ask(what=""):
        status, said = page.open(f"{url.rstrip('/')}/{what}", timeout=10)
        return json.loads(said) if status == 200 else None

    was, began = drive.wait("the app", ask, 120, 1), time.time()
    ids = [i["id"] for s in me.call("GET", f"/v1/environments/{apps.environment_of(me, project)}/services")["data"] for i in s["instances"]]
    watch = Watch(ids)
    visits = [Visits(app.slug, lambda app=app: app.ask("GET", PAGE[app.slug], timeout=10)[0]) for app in there] + [Visits("the console", console)]
    time.sleep(2)
    ask(f"take/{rate}")
    started = time.monotonic()
    drive.wait("another start", lambda: (now := ask()) and now["began"] != was["began"], 300, 0.2)
    took = time.monotonic() - started
    time.sleep(3)
    of = {visit.who: visit.over() for visit in visits}
    said = [i for s in me.call("GET", f"/v1/environments/{apps.environment_of(me, project)}/services")["data"] for i in s["instances"]]
    out.say(what="an app that takes more and more", way=f"{rate} MiB a second", n=n, seconds=round(took, 1), killed=large_files.killed(began),
            console=[(i["restarts"], i["last_exit"]) for i in said], memory=watch.over(16), visits=of, agent=agent_said(began))


def wrong(said):
    """Whether a line says that something was not measured, or not as it should be."""
    nobody = any(visits["none_count"] for visits in said.get("visits", {}).values())
    lost = said["what"].startswith("upload") and "status" in said and (said["status"] not in (200, 201, 204) or said["killed"] or said["restarts"])
    stays = said["what"] == "an app that takes more and more" and "console" in said and not any(last == "oom" for _, last in said["console"])
    return bool("error" in said or nobody or lost or stays)


def patiently(make, *args):
    """A registry that does not answer in time is asked again: nothing has begun then."""
    for wait in (20, 40, 60, 120, None):
        try:
            return make(*args)
        except RuntimeError as error:
            if wait is None or "did not answer in time" not in f"{error}":
                raise
        print(f"a registry did not answer in time; again in {wait} s", flush=True)
        time.sleep(wait)


def main():
    state_path, out_path, folder, agent = sys.argv[1:]
    apps.names_lead_to_the_edge()
    state, out = json.load(open(state_path)), large_files.Out(out_path)
    me, workspace = apps.owner(state), state["workspace"]
    out.say(what="the server", said=on_server("uname -r; free -m | sed -n 2p; cat /sys/kernel/mm/lru_gen/enabled"))
    with open(agent, "rb") as f:
        subprocess.run(["ssh", "-i", os.environ["SSH_KEY"], "-p", "2222", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                        "-o", "LogLevel=ERROR", "debian@127.0.0.1", "sudo tee /usr/local/bin/oxarium-node.new >/dev/null"], stdin=f, check=True)
    out.say(what="another agent", said=on_server(
        "chmod 0755 /usr/local/bin/oxarium-node.new && mv /usr/local/bin/oxarium-node.new $(readlink -f /usr/local/bin/oxarium-node) && "
        "systemctl restart oxarium-node && sleep 15 && systemctl is-active oxarium-node"))
    there = []
    for slug in ("forgejo", "nextcloud"):
        there.append(patiently(App, me, workspace, slug, folder))
        there[-1].ready()
    for app, other in (there, there[::-1]):
        for way, prepare in (("a new container", app.anew), ("a restarted container", app.again)):
            for n in range(ROUNDS):
                def turn(app=app, other=other, way=way, prepare=prepare, n=n):
                    upload(out, app, other, way, n, prepare(f"{way} {n}"))
                large_files.attempt(out, f"{app.slug}, {way}, {n}", turn)
    projects = []

    def leaks():
        patiently(apps.install, me, workspace, {"compose": FILE % json.dumps(TAKES)}, "Takes", projects)
        for rate in (200, 10, 3):
            for n in range(ROUNDS):
                large_files.attempt(out, f"takes {rate}, {n}", leak, out, me, projects[0], there, rate, n)

    def ends(n):
        """One that ends by itself, as after a fault of its own."""
        host = urllib.parse.urlsplit(apps.address(me, projects[0])).hostname
        path = f"/v1/environments/{apps.environment_of(me, projects[0])}/services"

        def main():
            return me.call("GET", path)["data"][0]["instances"][0]

        def there_again():
            try:
                return ask(host, "GET", "/", timeout=5)[0] == 200
            except (OSError, http.client.HTTPException):
                return False

        def back():
            drive.wait("another start", lambda: main()["restarts"] > was["restarts"], 300, 1)
            drive.wait("its page", there_again, 300, 1)

        def end():
            ask(host, "GET", "/end")
            time.sleep(1)

        was = main()
        out.say(what="an app that ends by itself", n=n, connections=after_its_end(host, "/", was["id"], end, back))

    large_files.attempt(out, "an app that takes more and more", leaks)
    for n in range(3):
        large_files.attempt(out, f"an app that ends by itself, {n}", ends, n)
    with open(out_path) as f:
        failed = [said for said in map(json.loads, f) if wrong(said)]
    sys.exit(f"{len(failed)} parts are not as they should be: {failed}" if failed else 0)


if __name__ == "__main__":
    main()
