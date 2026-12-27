#!/usr/bin/env python3
"""Two apps under visitors and the console, while the same server builds a project from Git (apps.sh, `building`; README.md
beside this file).

    building.py STATE.json OUT.jsonl DETAILS.json [MILLIS ...]    does it, in WORKDIR, and writes a line for each part of it
    building.py report DETAILS.json                               the table, in Markdown

WordPress is looked at twice a second and a small app ten times, and somebody uses the console, once a second. A visitor comes
when it is time, whether the one before has an answer or not, and the wait counts from then on. At first the server does
nothing else. Then a Next.js app is deployed from its repository, once for each of its commits: the first build loads
everything, and the others have its cache. At last nothing is done again.

Nobody but the build may end for memory, and everybody gets an answer. 95 of 100 visitors are to wait no more than a tenth longer
than without a build: the table says how it was, and it does not count, because the machine that this runs on has neighbours of its
own.

With MILLIS all of it is done once for each: so many thousandths of a processor a build may use. 0 is the console's own choice.

env: as apps.py; SSH_KEY; MEMORY_MB. The watcher (watch_memory.py) runs on the machine already and writes WATCHED there.
"""
import concurrent.futures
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

# Our template for Next.js without its Dockerfile, so that the server finds out by itself what it is. Each commit changes one line.
REPOSITORY, BRANCH = "https://github.com/oxarium/node.git", "try/next-app"
COMMITS = (
    "bbee26fb9ea570c92012d46a6e650816e0e180bc", "f463d8d9c94e5f36d574722428a4b26a63405f05", "72ebbb64ca7275a29d3a398d71e7ea2cccbfd835",
    "72f73f3a669e8ba00248b5203994abfbd58883de", "00826a5737cec8871673511e15a5915bddec7cdb",
)
QUIET_S = 90
BUILDS_ALONE_MB = 1800  # a smaller server builds only when somebody has said so
AT_REST, AGAIN = "nothing is built", "nothing is built again"
WATCHED = "/root/one-server/memory.jsonl"
MIB = 1 << 20
SMALL = """
import http.server


class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = ("<title>Small</title>" + "".join(f"<p>{n * n}</p>" for n in range(500))).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


http.server.ThreadingHTTPServer(("", 8080), Page).serve_forever()
"""
FILE = """\
services:
  app:
    image: python:3.14-alpine
    command: ["python", "-u", "-c", %s]
    ports: ["8080:8080"]
"""


# Only builds have this weight.
IDLE = (
    "while sleep 0.2; do for f in /sys/fs/cgroup/oxarium/*/cpu.weight; do "
    "[ \"$(cat $f 2>/dev/null)\" = 10 ] && echo 1 > $(dirname $f)/cpu.idle && echo marked $f; done; done"
)


class Visitors(threading.Thread):
    """So many a second, each of them when it is time. Noted are when, how long it waited, and whether there was an answer."""

    def __init__(self, who, a_second, ask):
        super().__init__(daemon=True)
        self.who, self.every, self.ask, self.seen, self.over = who, 1 / a_second, ask, [], threading.Event()
        self.pool = concurrent.futures.ThreadPoolExecutor(64)
        self.start()

    def one(self, due):
        try:
            good = self.ask()
        except Exception:  # noqa: BLE001 - whatever it was, there was no answer
            good = False
        self.seen.append((due, time.time() - due, bool(good)))

    def run(self):
        due = time.time()
        while not self.over.wait(max(0.0, due - time.time())):
            self.pool.submit(self.one, due)
            due += self.every

    def away(self):
        self.over.set()
        self.pool.shutdown()


def on_server(script):
    return drive.on_machine("sh", "-c", script)


def told(settings, there):
    """The console with other settings: it starts again with them."""
    for name, value in settings.items():
        on_server(f"sed -i '/^{name}=/d' /etc/oxarium/backend.env" + (f" && echo '{name}={value}' >> /etc/oxarium/backend.env" if value else ""))
    on_server("systemctl restart oxarium-backend")
    drive.wait("the console", there, 300, 2)


def deploy(me, environment, sha):
    """Every state that the deployment of a commit had, and when."""
    began = time.time()
    id = me.call("POST", f"/v1/environments/{environment}/deployments", {"source": {"type": "git", "sha": sha}})["id"]
    states = []
    while time.time() - began < 1800:
        d = me.call("GET", f"/v1/deployments/{id}")
        if not states or states[-1][1] != d["status"]:
            states.append((time.time(), d["status"]))
        if d["status"] == "ready":
            return {"states": states, "builds": d["builds"], "needs": d.get("needs"), "built": built(states)}
        if d["status"] in ("failed", "canceled", "superseded"):
            raise RuntimeError(f"deployment {d['status']}: {d.get('status_message')} {d.get('status_detail') or ''}")
        time.sleep(0.5)
    raise RuntimeError(f"the deployment is still {states[-1][1]} after half an hour")


def built(states):
    """When the build was over: the first state after it."""
    return next((at for at, status in states if status not in ("queued", "building")), states[-1][0])


def measure(state_path, out_path, details_path, *millis):
    state = json.load(open(state_path))
    me, projects = apps.owner(state), []
    workspace = state["workspace"]

    def there():
        try:
            return me.call("GET", "/v1/me")
        except Exception:  # noqa: BLE001 - whatever it is, it is not there yet
            return None

    drive.wait("the catalogue", lambda: len(me.call("GET", "/v1/apps")["data"]) > 0, seconds=180)
    apps.install(me, workspace, {"slug": "wordpress"}, "WordPress", projects)
    wordpress = apps.address(me, projects[0])
    apps.write_wordpress(wordpress)
    apps.install(me, workspace, {"compose": FILE % json.dumps(SMALL)}, "Small", projects)
    small = apps.address(me, projects[1])
    if int(os.environ["MEMORY_MB"]) < BUILDS_ALONE_MB:
        told({"BUILD_ON_SYSTEM_NODE": "true"}, there)
    drive.wait("builds from Git", lambda: "git" in me.call("GET", "/v1/meta")["features"], 300, 2)
    parts = []
    for limit in millis or ("0",):
        # 1: whatever a build may use, it uses only what nobody else wants at that moment.
        on_server("systemctl stop idle-builds 2>/dev/null; true")
        if limit == "1":
            on_server("systemd-run --quiet --collect --unit=idle-builds sh -c '" + IDLE + "'")
        elif limit != "0":
            told({"BUILD_CPU_MILLIS": limit}, there)
        project = me.call("POST", f"/v1/workspaces/{workspace}/projects", {"name": f"From Git {limit}"})
        me.call("POST", f"/v1/projects/{project['id']}/services", {"name": "web", "kind": "web"})
        me.call("PUT", f"/v1/projects/{project['id']}/repository", {"provider": "git", "url": REPOSITORY, "production_branch": BRANCH})
        environment = apps.environment_of(me, project)
        visitors = [
            Visitors("WordPress", 2, lambda: apps.is_there(apps.Page().open(wordpress)[0])),
            Visitors("a small app", 10, lambda: apps.Page().open(small)[0] == 200),
            Visitors("the console", 1, lambda: me.call("GET", f"/v1/projects/{projects[0]['id']}/app")),
        ]
        time.sleep(5)
        these = []
        for name, work in (
            (AT_REST, lambda: time.sleep(QUIET_S)),
            *((f"build {n}" + (", which loads everything" if n == 1 else ""), lambda sha=sha: deploy(me, environment, sha)) for n, sha in enumerate(COMMITS, 1)),
            (AGAIN, lambda: time.sleep(QUIET_S)),
        ):
            part = {"name": name, "millis": int(limit), "from": time.time()}
            try:
                part |= work() or {}
            except Exception as error:  # noqa: BLE001 - written down, the next part comes
                part["error"] = " ".join(f"{error}".split())[:1500]
            part["to"] = time.time()
            these.append(part)
            print(f"{name}, {limit} thousandths of a processor: {part['to'] - part['from']:.0f} s {part.get('error', '')}", flush=True)
            time.sleep(10)
        for visitor in visitors:
            visitor.away()
        marked = on_server("journalctl --no-pager -o cat -u idle-builds | grep -c marked || true").strip()
        print(f"{limit}: {marked} builds were marked until now", flush=True)
        samples = [json.loads(line) for line in drive.on_machine("cat", WATCHED, timeout=120).splitlines() if line.endswith("}")]
        kernel = drive.on_machine("journalctl", "--no-pager", "-k", "-o", "short-unix", timeout=60).splitlines()
        ended = [(float(line.split()[0]), whose(line)) for line in kernel if "oom-kill:" in line and "task_memcg=" in line]
        for part in these:
            look(part, samples, ended, visitors)
        rest = {who: usual([p for p in these if p["name"] in (AT_REST, AGAIN)], who) for who in these[0]["waits_ms"]}
        for part in these:
            part["rest"] = rest
        parts += these
        apps.remove(me, project)
    with open(details_path, "w") as f:
        json.dump({"memory": int(os.environ["MEMORY_MB"]), "parts": parts}, f, indent=1)
    bad = 0
    with open(out_path, "a") as f:
        for part in parts:
            row = {"test": f"beside a build: {label(part)}", "ok": not part["faults"], "seconds": round(part["to"] - part["from"], 1)}
            if part["faults"]:
                row["error"] = "; ".join(part["faults"])
                bad += 1
            f.write(json.dumps(row) + "\n")
            print(apps.line(row) + "".join(f"; said, not counted: {word}" for word in part["said"]), flush=True)
    return bad


def whose(line):
    """The container that the kernel's line is about, or the service."""
    group = re.search(r"task_memcg=([^,]*)", line)[1]
    return group.removeprefix("/oxarium/").split("/")[0] or group


def label(part):
    return part["name"] + (f", {part['millis']} thousandths of a processor" if part["millis"] else "")


def at(sorted_times, percent):
    return round(sorted_times[min(len(sorted_times) - 1, len(sorted_times) * percent // 100)], 1) if sorted_times else None


def usual(parts, who):
    """Of all visits without a build: half of them and 95 of 100 waited no longer than that."""
    waits = sorted(wait for part in parts for wait in part["waits_ms"][who])
    return at(waits, 50), at(waits, 95)


def look(part, samples, ended, visitors):
    """What the visitors, the machine and the kernel say of one part. Of a deployment only its build counts."""
    start, end = part["from"], part.get("built", part["to"])
    part["seconds"] = round(end - start, 1)
    part["visits"], part["waits_ms"], faults, part["said"] = {}, {}, [], []
    for visitor in visitors:
        asked = [(took, good) for due, took, good in visitor.seen if start <= due <= end]
        waits = sorted(took * 1000 for took, good in asked if good)
        part["waits_ms"][visitor.who] = [round(wait, 1) for wait in waits]
        part["visits"][visitor.who] = {"asked": len(asked), "no_answer": len(asked) - len(waits)} | (
            {"typical_ms": at(waits, 50), "slow_ms": at(waits, 95), "slowest_ms": at(waits, 100)} if waits else {}
        )
        if len(waits) != len(asked):
            faults.append(f"{visitor.who}: {len(asked) - len(waits)} of {len(asked)} had no answer")
    during = [s for s in samples if start <= s["at"] <= end]
    before = {name for s in samples if s["at"] < start for name in s["groups"]}
    if len(during) > 1:
        first, last = during[0], during[-1]
        seconds = last["at"] - first["at"]
        # user, nice, system, idle, waits for the disk, interrupts (two), taken by the host
        used = [b - a for a, b in zip(first["cpu"], last["cpu"])]
        part |= {
            "least_available_mib": min(s["available"] for s in during) // MIB,
            "busy_percent": round(100 * (sum(used) - used[3] - used[4]) / max(1, sum(used))),
            "stolen_percent": round(100 * used[7] / max(1, sum(used)), 1),
            "disk_busy_percent": round((last["disk"][4] - first["disk"][4]) / 10 / seconds) if first["disk"] else None,
        }
        new = {name for s in during for name in s["groups"] if name.startswith("i-") and name not in before}
        if "built" in part and new:
            of = {name: [(s["at"], s["groups"][name]) for s in during if name in s["groups"]] for name in new}
            name, build = max(of.items(), key=lambda one: one[1][-1][1]["cpu_us"])
            (began, _), (over, at_last) = build[0], build[-1]
            part["build"] = {
                "id": name, "own_mib": max(g["own"] for _, g in build) // MIB, "with_files_mib": max(g["now"] for _, g in build) // MIB,
                "processors": round(at_last["cpu_us"] / 1e6 / max(1, over - began), 2), "processor_s": round(at_last["cpu_us"] / 1e6),
            }
    own = part.get("build", {}).get("id")
    others = sorted({who for when, who in ended if start <= when <= end + 1 and who != own})
    if others:
        faults.append(f"the kernel has ended {', '.join(others)}")
    if any(start <= when <= end + 1 and who == own for when, who in ended):
        part["said"].append("the build was ended for its memory")
    part["faults"] = ([part["error"]] if "error" in part else []) + faults


def report(details_path):
    said = json.load(open(details_path))
    whom = list(said["parts"][0]["visits"])
    print(f"### Two apps and the console while the server builds a Next.js project, on a server with {said['memory']} MiB\n")
    print("| | Seconds | " + " | ".join(f"{who}: half, 95 of 100, slowest" for who in whom)
          + " | The build: own memory, processors | Memory left, at the least | Processors busy, taken by the host, disk busy | Without an answer |")
    print("| --- | ---: | " + "--- | " * len(whom) + "--- | ---: | ---: | ---: |")
    for p in said["parts"]:
        times = [", ".join(f"{p['visits'][who].get(name, '-')}" for name in ("typical_ms", "slow_ms", "slowest_ms")) + " ms" for who in whom]
        build = p.get("build")
        cells = [
            label(p), f"{p['seconds']}", *times, f"{build['own_mib']} MiB, {build['processors']}" if build else "-", f"{p.get('least_available_mib', '-')} MiB",
            ", ".join(f"{p.get(name, '-')} %" for name in ("busy_percent", "stolen_percent", "disk_busy_percent")), f"{sum(one['no_answer'] for one in p['visits'].values())} of {sum(one['asked'] for one in p['visits'].values())}",
        ]
        print("| " + " | ".join(cells) + " |")
    print()
    for millis in dict.fromkeys(p["millis"] for p in said["parts"]):
        these = [p for p in said["parts"] if p["millis"] == millis]
        builds = [p for p in these if "built" in p]
        for who in whom if builds else ():
            (half, slow), (now_half, now_slow) = these[0]["rest"][who], usual(builds, who)
            if None not in (half, slow, now_half, now_slow):
                before, after = usual(these[:1], who), usual(these[-1:], who)
                print(f"- {who}{f', {millis} thousandths' if millis else ''}: half of the visitors waited {half} ms without a build and {now_half} ms beside one "
                      f"({100 * now_half / half - 100:+.0f} %), 95 of 100 {slow} and {now_slow} ms ({100 * now_slow / slow - 100:+.0f} %). "
                      f"Without a build it was {before[0]} and {before[1]} ms before, {after[0]} and {after[1]} ms afterwards.")
    for p in said["parts"]:
        for fault in p["faults"]:
            print(f"\n**{label(p)}:** {fault}")
        for word in p["said"]:
            print(f"\n{label(p)}, not counted: {word}")


if __name__ == "__main__":
    if sys.argv[1] == "report":
        sys.exit(report(sys.argv[2]))
    apps.names_lead_to_the_edge()
    sys.exit(1 if measure(*sys.argv[1:]) else 0)
