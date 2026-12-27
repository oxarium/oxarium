#!/usr/bin/env python3
"""What Forgejo does with 256 MiB while it is sent 300 MB: its memory twice a second, what its threads wait for, and
whether it answers meanwhile, and the console beside it.

    at_the_limit.py STATE.json OUT.jsonl COMPOSE_DIR AGENT
"""
import http.client
import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "one-server")]
import apps  # noqa: E402
import drive  # noqa: E402
import large_files  # noqa: E402
from large_files import on_server  # noqa: E402

PATIENCE = 60
# MiB above its limit where it waits, and what is different on the whole server meanwhile, to find out why.
OLD_LISTS = ("echo n > /sys/kernel/mm/lru_gen/enabled", "echo y > /sys/kernel/mm/lru_gen/enabled")
SHORT_READS = ("for d in /sys/block/*/queue/read_ahead_kb; do echo 16 > $d; done", "for d in /sys/block/*/queue/read_ahead_kb; do echo 128 > $d; done")
ALL_WAYS = {
    "why": {"48": (48, None), "48, the old lists": (48, OLD_LISTS), "48, short reads": (48, SHORT_READS), "32": (32, None), "32, the old lists": (32, OLD_LISTS)},
    "rooms": {str(n): (n, None) for n in (64, 96, 128, 192, 256)},
    "small": {"16": (16, None), "32": (32, None), "48": (48, None)},
}
WAYS = ALL_WAYS[os.environ.get("WAYS") or "small"]
ROUNDS = int(os.environ.get("ROUNDS") or 2)

# Which files the kernel reads for whom in a few seconds, and how often the same page.
TRACE = r'''
import collections, glob, os, re, subprocess, sys, time
root, seconds, ids = "/sys/kernel/tracing", float(sys.argv[1]), sys.argv[2:]
def put(name, value):
    try:
        with open(f"{root}/{name}", "w") as f:
            f.write(value)
    except OSError as error:
        print(f"trace: {name}: {error}")
def lists():
    """The generations of its pages: age in ms, MiB in memory, MiB of files."""
    try:
        with open("/sys/kernel/debug/lru_gen") as f:
            text = f.read()
    except OSError as error:
        return print(f"lists: {error}")
    mine = False
    for line in text.splitlines():
        if line.startswith("memcg"):
            mine = any(id in line for id in ids)
        elif mine and not line.split()[0].startswith("node"):
            n, age, anon, file = (line.split() + ["0"] * 4)[:4]
            print(f"lists: {n} | {age} ms | {int(anon.rstrip('x')) >> 8} | {int(file.rstrip('x')) >> 8}")
if not os.path.exists(root + "/trace"):
    subprocess.run(["mount", "-t", "tracefs", "tracefs", root], check=False)
put("tracing_on", "0"); put("trace", ""); put("buffer_size_kb", "40960")
events = [e for e in ("mm_filemap_add_to_page_cache", "mm_filemap_fault") if os.path.exists(f"{root}/events/filemap/{e}")]
print("trace:", events)
lists()
for e in events:
    put(f"events/filemap/{e}/enable", "1")
put("tracing_on", "1")
time.sleep(seconds)
put("tracing_on", "0")
for e in events:
    put(f"events/filemap/{e}/enable", "0")
lists()
word = re.compile(r"^\s*(.+?)-(\d+)\s+.*?(mm_filemap_\w+): dev (\d+:\d+) ino ([0-9a-f]+) .*?ofs=(\d+)(?:.*?order=(\d+))?")
read, faults, who, sizes = (collections.defaultdict(collections.Counter) for _ in range(4))
lines = 0
with open(root + "/trace", errors="replace") as f:
    for line in f:
        m = word.match(line)
        if not m:
            continue
        lines += 1
        comm, _, event, dev, ino, ofs, order = m.groups()
        file, page = (dev, int(ino, 16)), int(ofs) >> 12
        if event == "mm_filemap_fault":
            faults[file][page] += 1
            who[file][comm] += 1
        else:
            sizes["all"][int(order or 0)] += 1
            for n in range(1 << int(order or 0)):
                read[file][page + n] += 1
put("trace", "")
print(f"trace: {lines} events in {seconds} s; pieces of 2^n pages: {dict(sizes['all'])}")
while not os.path.exists("/run/look-over") and seconds < 200:
    time.sleep(1)
    seconds += 1
for file in sorted(set(read) | set(faults), key=lambda f: -sum(read[f].values()))[:9]:
    pages, places = read[file], faults[file]
    path = subprocess.run(["find", "/", "-xdev", "-inum", str(file[1])], capture_output=True, text=True).stdout.split("\n")[0]
    often = sorted(places.values())
    print(f"trace: {path or file} | read {sum(pages.values())} pages, {len(pages)} different | faults {sum(often)} at {len(often)} pages, "
          f"half of them {often[len(often) // 2] if often else 0} times or more, one {often[-1] if often else 0} times | {dict(who[file].most_common(4))}")
'''

SAMPLE = r'''
import collections, glob, json, os, sys, time
ids, patience = sys.argv[2:], float(sys.argv[1])
def read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""
def pairs(text):
    return {line.split()[0]: int(line.split()[1]) for line in text.splitlines() if len(line.split()) == 2 and line.split()[1].isdigit()}
def full(text):
    return next((int(line.rsplit("=", 1)[1]) // 1000 for line in text.splitlines() if line.startswith("full")), 0)
def stacks(folder):
    seen = collections.Counter()
    for pid in read(folder + "/cgroup.procs").split():
        for task in glob.glob(f"/proc/{pid}/task/*"):
            name, state = read(task + "/comm").strip(), next((l.split()[1] for l in read(task + "/status").splitlines() if l.startswith("State:")), "?")
            calls = [l.split()[1].split("+")[0] for l in read(task + "/stack").splitlines() if len(l.split()) > 1]
            seen[f"{name} {state} " + " < ".join(calls[:9])] += 1
    return seen.most_common(14)
sys.stdout = open("/run/look.txt", "w", buffering=1)
began, last, shown = time.monotonic(), None, 0
print("t | now high max | anon shmem file mapped dirty writing | sock kernel | taken/s back/s | waits: memory io ms | user system ms | read wrote MB | events high max oom_kill | whole server: dirty writing free", flush=True)
while not os.path.exists("/run/look-over") and time.monotonic() - began < patience:
    at = time.monotonic() - began
    for folder in glob.glob("/sys/fs/cgroup/oxarium/i-*"):
        if not any(id in folder for id in ids):
            continue
        stat, events = pairs(read(folder + "/memory.stat")), pairs(read(folder + "/memory.events"))
        if not stat:
            continue
        io = collections.Counter()
        for line in read(folder + "/io.stat").splitlines():
            for word in line.split()[1:]:
                key, _, value = word.partition("=")
                io[key] += int(value) if value.isdigit() else 0
        now = dict(taken=stat.get("pgsteal", 0), back=stat.get("workingset_refault_file", 0), memory=full(read(folder + "/memory.pressure")),
                   io=full(read(folder + "/io.pressure")), **{k: pairs(read(folder + "/cpu.stat")).get(k + "_usec", 0) // 1000 for k in ("user", "system")})
        before, last = last or now, now
        mib = lambda name: stat.get(name, 0) >> 20
        limit = lambda name: (lambda v: v if v == "max" else str(int(v or 0) >> 20))(read(folder + "/" + name).strip())
        whole = pairs(read("/proc/vmstat"))
        free = next((int(l.split()[1]) >> 10 for l in read("/proc/meminfo").splitlines() if l.startswith("MemAvailable")), 0)
        d = {k: now[k] - before[k] for k in now}
        print(f"{at:5.1f} | {int(read(folder + '/memory.current') or 0) >> 20} {limit('memory.high')} {limit('memory.max')} | {mib('anon')} {mib('shmem')} {mib('file')} {mib('file_mapped')} "
              f"{mib('file_dirty')} {mib('file_writeback')} | {mib('sock')} {mib('kernel')} | {d['taken'] * 2} {d['back'] * 2} | {d['memory']} {d['io']} | {d['user']} {d['system']} | "
              f"{io['rbytes'] // 1000000} {io['wbytes'] // 1000000} | {events.get('high')} {events.get('max')} {events.get('oom_kill')} | "
              f"{whole.get('nr_dirty', 0) >> 8} {whole.get('nr_writeback', 0) >> 8} {free}", flush=True)
        if at > (12, 40, 90, 9999)[shown]:
            shown += 1
            for name, many in stacks(folder):
                print(f"      {many} x {name}", flush=True)
    time.sleep(max(0, 0.5 - (time.monotonic() - began - at)))
'''


class Watch(threading.Thread):
    def __init__(self, ids):
        super().__init__(daemon=True)
        self.ids = ids
        on_server("rm -f /run/look-over /run/look.txt")
        self.start()

    def run(self):
        drive.on_machine("python3", "-c", SAMPLE, str(PATIENCE + 80), *self.ids, timeout=PATIENCE + 120)

    def over(self):
        on_server("touch /run/look-over")
        self.join(60)
        return on_server("cat /run/look.txt")


class Trace(threading.Thread):
    """Looks for three seconds, five seconds after its start."""

    def __init__(self, ids):
        super().__init__(daemon=True)
        self.ids, self.said = ids, ""
        self.start()

    def run(self):
        time.sleep(5)
        self.said = drive.on_machine("python3", "-c", TRACE, "3", *self.ids, timeout=300)


class Visits(threading.Thread):
    """Asks for a small answer every two seconds."""

    def __init__(self, ask):
        super().__init__(daemon=True)
        self.ask, self.took, self.stop = ask, [], False
        self.start()

    def run(self):
        while not self.stop:
            began = time.monotonic()
            try:
                status = self.ask()
            except (OSError, http.client.HTTPException) as error:
                status = type(error).__name__
            self.took.append(f"{status}:{(time.monotonic() - began) * 1000:.0f}")
            time.sleep(2)


def console():
    c = http.client.HTTPSConnection(os.environ["CONSOLE"], 443, timeout=5, context=drive.tls())
    try:
        c.request("GET", "/healthz")
        return c.getresponse().status
    finally:
        c.close()


def send(app, name, sent):
    """As Forgejo's own page sends a file, and no longer than PATIENCE."""
    began, piece, mark = time.monotonic(), os.urandom(1_000_000), "a-form-with-a-large-file"
    before = f'--{mark}\r\nContent-Disposition: form-data; name="attachment"; filename="{name}"\r\nContent-Type: application/zip\r\n\r\n'.encode()
    after = f"\r\n--{mark}--\r\n".encode()

    def body():
        yield before
        for n in range(large_files.LARGE_MB):
            if time.monotonic() - began > PATIENCE:
                raise TimeoutError(f"only {n} MB in {PATIENCE} s")
            yield piece
            if n % 25 == 24:
                sent.append(f"{n + 1}:{time.monotonic() - began:.1f}")
        yield after

    size = {"Content-Length": str(len(before) + large_files.LARGE_MB * 1_000_000 + len(after)), "Content-Type": f"multipart/form-data; boundary={mark}"}
    who = large_files.basic(app.user, app.password)
    return app.ask("POST", f"/api/v1/repos/{app.user}/large/releases/{app.release}/assets?name={name}", body(), {**who, **size}, timeout=60)[:2]


def prepare(way, instances):
    """What this way changes, at the container that runs."""
    files, _ = WAYS[way]
    # Nobody ends it but the kernel.
    folders = " ".join(f"/sys/fs/cgroup/oxarium/i-{id}-g*" for id in instances)
    on_server("systemctl stop oxarium-node; "
              f"for f in {folders}; do [ -d $f ] && echo {256 + files + 32}M > $f/memory.max && echo {256 + files}M > $f/memory.high; done; true")


def one(out, app, way, n):
    began = time.time()
    instances = [i["id"] for s in app.services().values() for i in s["instances"]]
    restarts = app.restarts()
    prepare(way, instances)
    watch, sent = Watch(instances), []
    visits, beside = Visits(lambda: app.ask("GET", "/api/healthz", timeout=5)[0]), Visits(console)
    time.sleep(2)
    # Looking has its price: the first time only.
    started, trace = time.monotonic(), Trace(instances) if n == 0 else None
    try:
        status, said = send(app, f"{way.replace(' ', '-')}-{n}.zip", sent)
    except Exception as error:  # noqa: BLE001 - it is what is looked for
        status, said = 0, f"{type(error).__name__} {error}"
    took = time.monotonic() - started
    time.sleep(3)
    visits.stop = beside.stop = True
    table = watch.over()
    if trace:
        trace.join(120)
    on_server("systemctl start oxarium-node; sleep 5")
    print(f"---- {way}, {n}: {status} after {took:.1f} s; {said[:200] if status not in (200, 201) else ''}", flush=True)
    print("sent MB:s " + " ".join(sent) + "\nanswers " + " ".join(visits.took) + "\nconsole " + " ".join(beside.took), flush=True)
    print(trace.said if trace else "", flush=True)
    lines = table.splitlines()
    # Every half second at first, and later every third line.
    for number, line in enumerate(lines):
        if number < 70 or line.startswith("      ") or number % 3 == 0:
            print(line, flush=True)
    print("agent: " + on_server(
        f"journalctl -u oxarium-node --no-pager -o cat --since @{began:.0f} | grep -vE 'DEBUG|TRACE' | cut -c1-400 | tail -25").replace("\n", "\nagent: "), flush=True)
    out.say(what="upload forgejo", way=way, n=n, status=status, seconds=round(took, 1), killed=large_files.killed(began), restarts=app.restarts() - restarts)


def main():
    state_path, out_path, folder, agent = sys.argv[1:]
    apps.names_lead_to_the_edge()
    state, out = json.load(open(state_path)), large_files.Out(out_path)
    me, workspace = apps.owner(state), state["workspace"]
    out.say(what="the server", said=on_server(
        "uname -r; free -m | sed -n 2p; cat /sys/kernel/mm/lru_gen/enabled; cat /sys/fs/cgroup/oxarium/cgroup.subtree_control; findmnt -no FSTYPE,OPTIONS /; sysctl -n vm.dirty_ratio vm.dirty_background_ratio | paste -sd' '"))
    with open(agent, "rb") as f:
        subprocess.run(["ssh", "-i", os.environ["SSH_KEY"], "-p", "2222", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                        "-o", "LogLevel=ERROR", "debian@127.0.0.1", "sudo tee /usr/local/bin/oxarium-node.new >/dev/null"], stdin=f, check=True)
    out.say(what="another agent", said=on_server(
        "chmod 0755 /usr/local/bin/oxarium-node.new && mv /usr/local/bin/oxarium-node.new $(readlink -f /usr/local/bin/oxarium-node) && "
        "systemctl restart oxarium-node && sleep 15 && systemctl is-active oxarium-node"))
    app = large_files.App(me, workspace, "forgejo", folder)
    app.ready()
    for n in range(ROUNDS):
        for way, (_, server) in WAYS.items():
            def turn(way=way, server=server, n=n):
                # Each in a new container.
                if server:
                    on_server(server[0])
                more = f'      TURN: "{way} {n}"\n'
                apps.update(me, app.project, {"compose": app.compose.replace("    environment:\n", "    environment:\n" + more, 1), "settings": app.settings})
                drive.wait("its page", lambda: app.ask("GET", "/api/healthz", timeout=5)[0] == 200, 300, 3)
                try:
                    one(out, app, way, n)
                finally:
                    if server:
                        on_server(server[1])
            large_files.attempt(out, way, turn)


main()
