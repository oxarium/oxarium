#!/usr/bin/env python3
"""What fits into a container with little memory, on an installed server (a try; nothing of it stays).

    what_fits.py STATE.json OUT.json
    what_fits.py report OUT.json          the tables, in Markdown

Each program runs in a container of its own for each limit, as a cron service that is run by hand. A watcher on the server reads
thirty times a second what the kernel counts for the container, and what its shim takes beside that. Then ten containers that do
nothing: how much less the server has by then, and how much of it lies inside their limits.

env: as apps.py; LIMITS (MiB, with blanks between them); ONLY (a part of the names of the programs that run)
"""
import base64
import datetime
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "one-server")]
import apps  # noqa: E402
import drive  # noqa: E402

PYTHON = "docker.io/library/python:3.14-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0"
NODE = "docker.io/library/node:24-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202"
PIP = "HOME=/tmp pip install -q --no-cache-dir --disable-pip-version-check --root-user-action=ignore --target /tmp/p "
NPM = "export HOME=/tmp/home npm_config_cache=/tmp/npm npm_config_update_notifier=false CI=1; mkdir -p $HOME; "

A_CSV = """
import csv, random
with open('/tmp/in.csv', 'w', newline='') as f:
    out = csv.writer(f)
    out.writerow(['day', 'shop', 'amount'])
    for n in range(%d):
        out.writerow([n %% 365, 'shop-%%03d' %% (n %% 200), round(random.random() * 1000, 2)])
"""
LINES = """
import csv, os
total = 0.0
with open('/tmp/in.csv', newline='') as f:
    for row in csv.DictReader(f):
        total += float(row['amount'])
print(os.path.getsize('/tmp/in.csv') >> 20, 'MiB', round(total))
"""
WHOLE = """
import csv, json, os
with open('/tmp/in.csv', newline='') as f:
    rows = list(csv.DictReader(f))
with open('/tmp/out.json', 'w') as f:
    json.dump(rows, f)
with open('/tmp/out.json') as f:
    print(len(json.load(f)), 'rows', os.path.getsize('/tmp/out.json') >> 20, 'MiB')
"""
CHART = """
import sys
sys.path.insert(0, '/tmp/p')
import matplotlib
matplotlib.use('Agg')
import pandas
table = pandas.read_csv('/tmp/in.csv').groupby('day')['amount'].sum()
table.plot(figsize=(10, 5)).figure.savefig('/tmp/chart.png', dpi=120)
import os
print(os.path.getsize('/tmp/chart.png'), 'bytes of a chart')
"""


def python(*parts):
    """The parts, one program after the other, without a word that a shell would read."""
    return " && ".join(f"python3 -c \"import base64; exec(base64.b64decode('{base64.b64encode(p.encode()).decode()}'))\"" for p in parts)


PROGRAMS = (
    ("nothing for 8 s", PYTHON, "exec sleep 8"),
    ("python: print(1)", PYTHON, "exec python3 -c 'print(1)'"),
    ("python: a CSV of 10 MB, line by line", PYTHON, python(A_CSV % 500_000, LINES)),
    ("python: 100,000 lines of it whole, and as JSON", PYTHON, python(A_CSV % 100_000, WHOLE)),
    ("pip install requests", PYTHON, PIP + "requests"),
    ("pip install pandas matplotlib", PYTHON, PIP + "pandas matplotlib"),
    ("the same, and a chart of 100,000 lines", PYTHON, PIP + "pandas matplotlib && " + python(A_CSV % 100_000, CHART)),
    ("node: console.log(1)", NODE, "exec node -e 'console.log(1)'"),
    ("npm install express", NODE, NPM + "mkdir /tmp/a && cd /tmp/a && npm init -y >/dev/null && npm install --no-audit --no-fund express"),
    ("npm create vite, npm install, npm run build", NODE, NPM + "cd /tmp && npm create -y vite@latest a -- --template react --no-interactive "
     "</dev/null && cd a && npm install --no-audit --no-fund && npm run build"),
)

WATCHER = r'''
import json, os, signal, sys, time

ROOT, seen = "/sys/fs/cgroup/oxarium", {}


def read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def table(path):
    return {name: int(value) for name, _, value in (line.partition(" ") for line in read(path).splitlines()) if value.strip().isdigit()}


def shim_of(name):
    for pid in filter(str.isdigit, os.listdir("/proc")):
        words = read(f"/proc/{pid}/cmdline").split("\0")
        if words[0].rsplit("/", 1)[-1].startswith("containerd-shim-") and name in words:
            return pid


def pss(pid):
    for line in read(f"/proc/{pid}/smaps_rollup").splitlines():
        if line.startswith("Pss:"):
            return int(line.split()[1]) << 10
    return 0


def ends(*_):
    # What is still there: the container of a run stays until the next one.
    out.write("".join(json.dumps(s) + "\n" for s in seen.values()))
    sys.exit()


out = open(sys.argv[1], "a", buffering=1)
signal.signal(signal.SIGTERM, ends)
lines_before = 0
while True:
    now, there = time.time(), set()
    # The kernel's one table of connections, for the whole server.
    lines = int(read("/proc/sys/net/netfilter/nf_conntrack_count") or 0)
    grown, lines_before = max(0, lines - lines_before), lines
    for folder in os.scandir(ROOT):
        if not folder.name.startswith("i-"):
            continue
        key = (folder.name, folder.inode())
        there.add(key)
        s = seen.get(key)
        if s is None:
            s = seen[key] = {"name": folder.name, "first": now, "looks": 0, "most": {}, "shim": 0, "pid": None, "lines": lines, "more_lines": 0, "new_lines": 0}
        parts = table(f"{folder.path}/memory.stat")
        parts = {name: parts.get(name, 0) for name in ("anon", "file", "shmem", "kernel")}
        parts["peak"] = int(read(f"{folder.path}/memory.peak") or 0)
        for name, value in parts.items():
            s["most"][name] = max(s["most"].get(name, 0), value)
        events = table(f"{folder.path}/memory.events")
        if events:
            s["events"] = events
        # A shim takes the most when the program has started, and then no less.
        if s["looks"] % 8 == 4:
            s["pid"] = s["pid"] or shim_of(folder.name)
            s["shim"] = max(s["shim"], pss(s["pid"]) if s["pid"] else 0)
        s["more_lines"] = max(s["more_lines"], lines - s["lines"])
        s["new_lines"] += grown
        s["looks"] += 1
        s["last"] = now
    for key in set(seen) - there:
        out.write(json.dumps(seen.pop(key)) + "\n")
    time.sleep(0.03)
'''

# What the server has, with nothing in memory that it could read again.
HAS = r'''
import glob, json, os, time
os.sync()
open("/proc/sys/vm/drop_caches", "w").write("3")
time.sleep(1)
memory = {l.split(":")[0]: int(l.split()[1]) << 10 for l in open("/proc/meminfo")}


def pss(pid):
    try:
        return next(int(l.split()[1]) << 10 for l in open(f"/proc/{pid}/smaps_rollup") if l.startswith("Pss:"))
    except (OSError, StopIteration):
        return 0


who = {"shims": 0, "containerd": 0, "agent": 0}
for pid in filter(str.isdigit, os.listdir("/proc")):
    try:
        name = os.path.basename(open(f"/proc/{pid}/cmdline").read().split("\0")[0])
    except OSError:
        continue
    for part, begins in (("shims", "containerd-shim-"), ("containerd", "containerd"), ("agent", "oxarium-node")):
        if name.startswith(begins):
            who[part] += pss(pid)
            break
inside = [int(open(f + "/memory.current").read()) for f in glob.glob("/sys/fs/cgroup/oxarium/i-*")]
table = {n: int(open(f"/proc/sys/net/netfilter/nf_conntrack_{n}").read()) for n in ("max", "buckets")}
kinds = {n: memory[n] for n in ("MemTotal", "MemAvailable", "MemFree", "Slab", "SUnreclaim", "KernelStack", "PageTables", "Percpu")}
print(json.dumps({**kinds, **who, "inside": sum(inside), "containers": len(inside), "table": table}))
'''


def has():
    return json.loads(drive.on_machine("python3", "-I", "-B", "-c", HAS))


def production(me, workspace, name):
    made = me.call("POST", f"/v1/workspaces/{workspace}/projects", {"name": name})
    return f"/v1/environments/{apps.environment_of(me, made)}"


def deploy(me, place, config, images):
    source = {"type": "images", "images": images, "config": config, "migrations": []}
    apps.deployed(me, me.call("POST", f"{place}/deployments", {"source": source})["id"])
    return {s["service_name"]: s["service_id"] for s in me.call("GET", f"{place}/services")["data"]}


def ran(me, place, service, seconds=660):
    """How a run has ended that is started now."""
    path = f"{place}/services/{service}/runs"
    before = [r["scheduled_for"] for r in me.call("GET", path)["data"]]
    me.call("POST", path)

    def over():
        listed = me.call("GET", path)["data"]
        return listed[0] if listed and listed[0]["scheduled_for"] not in before and listed[0]["state"] != "running" else None

    return drive.wait("the end of the run", over, seconds=seconds, every=1)


def said_of(instance, since):
    """What the agent has said of it for its memory, and the last words of the program."""
    script = ('journalctl -u oxarium-node -o cat --no-pager --since="@$1" | grep -F "$2" | grep -iE "memory|limit|oom" | tail -n 3 | cut -c1-400; '
              # The agent makes a hole over what it has read of such a file: many bytes that are nothing.
              'tail -qc 20000 /var/log/oxarium-node/i-$2-g*.stderr.log | tr -d "\\000" | tail -n 4 | cut -c1-300')
    return drive.on_machine("sh", "-c", script, "sh", str(int(since)), instance).splitlines()


def measure(state_path, out_path):
    state = json.load(open(state_path))
    me, workspace = apps.owner(state), state["workspace"]
    limits = [int(m) for m in os.environ["LIMITS"].split()]
    only, rows, d = os.environ.get("ONLY", ""), [], {}

    def keep():
        with open(out_path, "w") as f:
            json.dump({"limits": limits, "rows": rows, **d}, f)

    drive.on_machine("sh", "-c", 'printf %s "$1" >/root/watcher.py; systemd-run --quiet --unit what-fits python3 -I -B /root/watcher.py /root/what-fits.jsonl',
                     "sh", WATCHER)
    place = production(me, workspace, "What fits")
    asked_for = False
    for name, image, command in PROGRAMS:
        if only not in name:
            continue
        config = "".join(f'[services.m{m}]\nkind = "cron"\nschedule = "0 0 1 1 *"\ntimeout_s = 600\nstart = {json.dumps(command)}\n\n' for m in limits)
        services = deploy(me, place, config, {f"m{m}": image for m in limits})
        if not asked_for:
            asked_for = True
            # On a server of one's own that number is a weight and no limit: each has the whole processor.
            cpu = {s["service_id"]: s["resources"]["cpu_millis"] for s in me.call("GET", f"{place}/services")["data"]}
            for m in limits:
                service = services[f"m{m}"]
                me.call("PATCH", f"{place}/services/{service}", {"resources": {"cpu_millis": cpu[service], "memory_bytes": m << 20}})
            time.sleep(15)
        for m in reversed(limits):
            service, since = services[f"m{m}"], time.time() - 5
            run = ran(me, place, service)
            instance = apps.platform(f"SELECT id FROM instances WHERE service_id = '{service}' ORDER BY created_at DESC LIMIT 1").strip()
            row = {"program": name, "limit": m, "instance": instance, **{k: run[k] for k in ("state", "exit_code", "started_at", "finished_at")}}
            if run["state"] != "succeeded":
                row["said"] = said_of(instance, since)
            rows.append(row)
            print(json.dumps(row), flush=True)
            keep()
    time.sleep(3)
    drive.on_machine("systemctl", "stop", "what-fits")
    d["watched"] = [json.loads(line) for line in drive.on_machine("cat", "/root/what-fits.jsonl").splitlines()]
    keep()
    # So long that containerd rests again.
    time.sleep(100)
    d["before"] = has()
    ten = {f"w{n}": PYTHON for n in range(10)}
    deploy(me, production(me, workspace, "Ten that do nothing"), "".join(f'[services.{n}]\nkind = "worker"\nstart = "exec sleep 100000"\n\n' for n in ten), ten)
    time.sleep(100)
    d["after"] = has()
    keep()


# ---------------------------------------------------------------- the tables


def moment(text):
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp() if text else None


def seconds(run):
    a, b = moment(run["started_at"]), moment(run["finished_at"])
    return b - a if a and b else None


def mib(n):
    return f"{n / (1 << 20):.0f}"


def report(path):
    d = json.load(open(path))
    limits, watched = d["limits"], d.get("watched", [])

    def most(row):
        """The watcher's words on this run: its container has the instance's name, and was new when the run began."""
        began = moment(row["started_at"] or row["finished_at"])
        those = [w for w in watched if row["instance"] in w["name"] and abs(w["first"] - began) < 20]
        return min(those, key=lambda w: abs(w["first"] - began)) if those else None

    print("## What fits (seconds; the most that was counted, MiB)\n")
    print("| | " + " | ".join(f"{m} MiB" for m in limits) + " |\n| --- |" + " --- |" * len(limits))
    for name in dict.fromkeys(r["program"] for r in d["rows"]):
        cells = []
        for m in limits:
            row = next((r for r in d["rows"] if r["program"] == name and r["limit"] == m), None)
            if not row:
                cells.append("–")
                continue
            w, s = most(row), seconds(row)
            how = "" if row["state"] == "succeeded" else f"**{row['state']} ({row['exit_code']})** "
            cells.append(f"{how}{'?' if s is None else f'{s:.1f}'} s; {mib(w['most']['peak']) if w else '?'}")
        print(f"| {name} | " + " | ".join(cells) + " |")
    print("\nWhat the shim took beside it at the most, MiB: " + ", ".join(sorted({mib(w["shim"]) for w in watched if w["shim"]}, key=int)))
    lines = {}
    for r in d["rows"]:
        if w := most(r):
            lines.setdefault(r["program"], []).append((w["more_lines"], w["new_lines"], w["last"] - w["first"]))
    print("\nConnections in the kernel's table, the most at once, and all new ones, at every limit: "
          + "; ".join(f"{name}: " + ", ".join(f"{a}/{b}" for a, b, _ in those) for name, those in lines.items()))
    nothing = [w for r in d["rows"] if r["program"].startswith("nothing") for w in [most(r)] if w]
    if nothing:
        print("\nA container that does nothing, at the most, MiB: " + "; ".join(
            ", ".join(f"{k} {mib(v)}" for k, v in w["most"].items()) for w in nothing))
    for row in (r for r in d["rows"] if r["state"] != "succeeded"):
        print(f"\n- {row['program']}, {row['limit']} MiB: {row['state']} ({row['exit_code']}): " + " / ".join(row.get("said", [])[-5:]))
    if "after" in d:
        a, b = d["before"], d["after"]
        print(f"\nThe kernel's table of connections: {b['table']}")
        n = b["containers"] - a["containers"]
        print(f"\n## {n} containers that do nothing, on a server with {mib(b['MemTotal'])} MiB\n\n| KiB for each | |\n| --- | --- |")
        each = lambda x: f"{x / n / 1024:.0f}"  # noqa: E731
        whole = a["MemAvailable"] - b["MemAvailable"]
        inside = b["inside"] - a["inside"]
        print(f"| the server has less by | {each(whole)} |\n| of it inside their limits | {each(inside)} |\n| outside | {each(whole - inside)} |")
        for name in ("shims", "containerd", "agent", "Slab", "SUnreclaim", "KernelStack", "PageTables", "Percpu"):
            print(f"| {name}, more than before | {each(b[name] - a[name])} |")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    if sys.argv[1] == "report":
        report(sys.argv[2])
    else:
        apps.names_lead_to_the_edge()
        measure(*sys.argv[1:])
