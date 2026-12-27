#!/usr/bin/env python3
"""From a call to the first line that a program prints in a container of its own, on an installed server (a try; nothing of it stays).

    first_line.py STATE.json OUT.json
    first_line.py report OUT.json         the tables, in Markdown

A cron service is run by hand: its image is there, and its container is made, started, says what time it is, and ends. Every step on
the way has its time in the agent's journal and in containerd's events. Then a command in a container that runs, through the console.
Then what the runtimes need without any of us: with a container of its own for each program, with a command in one that runs, and with
a first process that starts what it is told. And how much longer the web router waits for an app when it asks over a new connection
instead of one that it has kept.
"""
import json
import os
import statistics
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "one-server")]
import apps  # noqa: E402
import drive  # noqa: E402

IMAGE = "docker.io/library/python:3.14-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0"
SAYS = "import time; print(time.time(), flush=True)"
WEB = '[services.web]\nkind = "web"\nport = 8080\nstart = "exec python3 -m http.server 8080 --protocol HTTP/1.1"\n'
JOB = '\n[services.j%d]\nkind = "cron"\nschedule = "0 0 1 1 *"\ntimeout_s = 60\nstart = "exec python3 -c \'' + SAYS + "'\"\n"

THERE = r'''
import datetime, glob, http.client, json, os, re, shlex, shutil, socket, ssl, subprocess, sys, threading, time, traceback

asked = json.load(sys.stdin)
TLS = ssl._create_unverified_context()
SAYS, LAB = asked["says"], "/root/first-line"


class Line(http.client.HTTPSConnection):
    def connect(self):
        self.sock = TLS.wrap_socket(socket.create_connection((asked["edge"], 443), 60), server_hostname=self.host)


def call(path, body=None, method="POST"):
    """When it was sent, when it was answered, and what: over a connection of its own, as somebody's first call."""
    began, line = time.time(), Line(asked["host"], timeout=60)
    headers = {"Cookie": asked["cookie"], "Origin": "https://" + asked["host"], "Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    line.request(method, path, None if body is None else json.dumps(body), headers)
    answer = line.getresponse()
    said = answer.read()
    if answer.status not in (200, 201, 204):
        raise SystemExit(f"{path}: {answer.status} {said[:500]!r}")
    return began, time.time(), json.loads(said) if said else None


def output_of(*command):
    return subprocess.run(command, capture_output=True, text=True).stdout.strip()


def awake():
    return output_of("systemctl", "is-active", "containerd") == "active"


def printed(instance, since):
    """What the program has said, and when it could be read here. Once a second the agent makes a hole where it has read a file: a line
    that nobody has seen by then is missed."""
    while time.time() < since + 20:
        for path in glob.glob(f"/var/log/oxarium-node/i-{instance}-g*.stdout.log"):
            with open(path, "rb") as f:
                later = [float(w) for w in f.read().replace(b"\0", b" ").split() if float(w) > since]
            if later:
                return later[-1], time.time()
        time.sleep(0.004)
    return None, None


def over(place, service, since):
    """When the console has said for the first time that the run is over."""
    while time.time() < since + 60:
        _, at, listed = call(f"{place}/services/{service}/runs", method="GET")
        # The newest one comes first. It is named by the second in which it began, and may not be there yet.
        if listed["data"] and listed["data"][0]["state"] != "running":
            began = datetime.datetime.fromisoformat(listed["data"][0]["scheduled_for"].replace("Z", "+00:00")).timestamp()
            if began >= int(since):
                return at
        time.sleep(0.02)
    raise SystemExit(f"{service}: its run does not end")


def job(place, service, instance, kind):
    was = awake()
    sent, answered, _ = call(f"{place}/services/{service}/runs")
    said, read = printed(instance, sent)
    known = over(place, service, sent) if said else None
    runs.append({"kind": kind, "instance": instance, "awake": was, "sent": sent, "answered": answered, "said": said, "read": read, "over": known})
    time.sleep(2)


def until_asleep():
    for _ in range(300):
        if not awake():
            break
        time.sleep(1)
    time.sleep(2)


def listen():
    """containerd's own words, as long as it runs."""
    listener = subprocess.Popen(["ctr", "-n", namespace, "events"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    threading.Thread(target=lambda: events.extend(listener.stdout), daemon=True).start()
    return listener


def command(kind):
    was = awake()
    sent, answered, a = call(f"{asked['web'][0]}/services/{asked['web'][1]}/commands", {"command": ["python3", "-c", SAYS], "wait_s": 20})
    commands.append({"kind": kind, "awake": was, "sent": sent, "answered": answered, "said": float(a["stdout"])})


def bundle(name, args):
    folder = f"{LAB}/{name}"
    os.makedirs(folder, exist_ok=True)
    quiet = ["nosuid", "noexec", "nodev"]
    spec = {
        "ociVersion": "1.0.2", "hostname": name, "root": {"path": f"{LAB}/rootfs"},
        "process": {"args": args, "cwd": "/", "user": {"uid": 0, "gid": 0}, "env": ["PATH=/usr/local/bin:/usr/bin:/bin", "HOME=/tmp"]},
        "mounts": [
            {"destination": "/proc", "type": "proc", "source": "proc"},
            {"destination": "/dev", "type": "tmpfs", "source": "tmpfs", "options": ["nosuid", "mode=755"]},
            {"destination": "/sys", "type": "sysfs", "source": "sysfs", "options": [*quiet, "ro"]},
        ],
        "linux": {
            "cgroupsPath": f"/first-line/{name}", "resources": {"memory": {"limit": 512 << 20}},
            "namespaces": [{"type": t} for t in ("pid", "ipc", "uts", "mount", "network")],
        },
    }
    with open(f"{folder}/config.json", "w") as f:
        json.dump(spec, f)
    return folder


def timed(*line):
    began = time.time()
    done = subprocess.run(line, capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"{line}: {done.stderr[-600:]}")
    words = done.stdout.split()
    return {"whole": time.time() - began, "line": float(words[0]) - began if words else None}


def without_us(rounds, out):
    """The runtimes alone, with the image's own files and nothing prepared."""
    subprocess.run(["systemctl", "start", "containerd"], check=True)
    os.makedirs(f"{LAB}/rootfs", exist_ok=True)
    image = next(i for i in output_of("ctr", "-n", namespace, "images", "ls", "-q").split() if "library/python" in i)
    subprocess.run(["ctr", "-n", namespace, "images", "mount", "--rw", image, f"{LAB}/rootfs"], check=True, capture_output=True)
    programs = {"true": ["/usr/bin/true"], "python": ["/usr/local/bin/python3", "-c", SAYS]}
    for name, runtime in (("gvisor", shutil.which("runsc")), ("runc", shutil.which("runc"))):
        root = ["--root", f"/run/first-line-{name}"]
        for n in range(rounds):
            for what, args in programs.items():
                id = f"{name}-{what}-{n}"
                out.append({"runtime": name, "what": what, **timed(runtime, *root, "run", "--bundle", bundle(id, args), id)})
        stays = f"{name}-stays"
        subprocess.run([runtime, *root, "run", "--detach", "--bundle", bundle(stays, ["/usr/bin/sleep", "3600"]), stays], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for n in range(rounds):
            for what, args in programs.items():
                out.append({"runtime": name, "what": f"{what}, in one that runs", **timed(runtime, *root, "exec", stays, *args)})
        subprocess.run([runtime, *root, "delete", "--force", stays], capture_output=True)
        out += by_the_first_process(name, runtime, root, programs, rounds)


def by_the_first_process(name, runtime, root, programs, rounds):
    """The first process of a container reads what it is to start, as one of ours would, and nobody else is asked."""
    id, out = f"{name}-first", []
    reads = 'while read -r line; do eval "$line"; echo over; done'
    box = subprocess.Popen([runtime, *root, "run", "--bundle", bundle(id, ["/bin/sh", "-c", reads]), id], text=True, bufsize=1,
                           stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    for n in range(rounds + 1):
        for what, args in programs.items():
            began, line = time.time(), None
            box.stdin.write(shlex.join(args) + "\n")
            while (said := box.stdout.readline().strip()) != "over":
                if not said and box.poll() is not None:
                    raise SystemExit(f"{id} has ended")
                line = float(said)
            # The first time is the start of the container.
            if n:
                out.append({"runtime": name, "what": f"{what}, by the first process", "whole": time.time() - began,
                            "line": line - began if line else None})
    box.stdin.close()
    box.wait(30)
    return out


def after_a_pause(instance, rounds):
    """Seconds until an app has answered over a connection that has done nothing for a while, and over a new one."""
    lines = output_of("journalctl", "-u", "oxarium-node", "-o", "cat", "--no-pager").splitlines()
    address = json.loads(next(l for l in reversed(lines) if instance in l and '"creating app instance"' in l and '"address"' in l))["address"]

    def answer(line):
        # Only the head of an answer: it comes in one piece, so that nobody waits for an acknowledgement.
        line.sendall(b"HEAD / HTTP/1.1\r\nHost: web\r\n\r\n")
        seen = b""
        while b"\r\n\r\n" not in seen:
            more = line.recv(65536)
            if not more:
                raise SystemExit("the app has closed a connection")
            seen += more

    def connect():
        line = socket.create_connection((address, 8080), 10)
        line.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return line

    out, kept = [], connect()
    answer(kept)
    for _ in range(rounds):
        time.sleep(1.5)
        began = time.perf_counter()
        answer(kept)
        over = time.perf_counter()
        time.sleep(1.5)
        start = time.perf_counter()
        new = connect()
        there = time.perf_counter()
        answer(new)
        end = time.perf_counter()
        new.close()
        out.append({"kept": over - began, "connect": there - start, "new": end - start})
    return out


runs, events, commands, alone, problems, began = [], [], [], [], [], time.time()
half = len(asked["jobs"]) // 2


def runs_awake():
    listener = listen()
    time.sleep(1)
    for n in range(half + asked["rounds"]):
        job(*asked["jobs"][n % half], "its first run" if n < half else "a later run")
    listener.kill()


def commands_awake():
    for _ in range(asked["rounds"]):
        command("containerd is awake")
        time.sleep(2.2)


def runs_asleep():
    for n in range(2 * half):
        until_asleep()
        job(*asked["jobs"][half + n % half], "its first run, containerd asleep" if n < half else "a later run, containerd asleep")


def commands_asleep():
    for _ in range(3):
        until_asleep()
        command("containerd was asleep")


def part(what, *given):
    """One that fails takes nothing away from the others."""
    try:
        return what(*given)
    except (Exception, SystemExit) as e:
        problems.append(f"{what.__name__}: {traceback.format_exc()[-1200:]}")
        return []


subprocess.run(["systemctl", "start", "containerd"], check=True)
namespace = next(n for n in output_of("ctr", "namespaces", "ls", "-q").split() if "oxarium" in n)
for what in (runs_awake, commands_awake, runs_asleep, commands_asleep):
    part(what)
connections = part(after_a_pause, asked["web"][2], 4 * asked["rounds"])
part(without_us, asked["rounds"], alone)
journal = []
for text in output_of("journalctl", "-u", "oxarium-node", "-u", "containerd", "-o", "json", f"--since=@{began:.0f}", "--no-pager").splitlines():
    entry = json.loads(text)
    if isinstance(entry.get("MESSAGE"), str):
        journal.append([int(entry["__REALTIME_TIMESTAMP"]) / 1e6, entry.get("SYSLOG_IDENTIFIER"), entry["MESSAGE"][:700]])
machine = {"kernel": output_of("uname", "-r"), "processor": re.search(r"model name\s*: (.*)", open("/proc/cpuinfo").read())[1],
           "processors": os.cpu_count(), "memory_mib": int(re.search(r"MemTotal:\s*(\d+)", open("/proc/meminfo").read())[1]) >> 10,
           "runsc": output_of("runsc", "--version").splitlines()[0]}
print(json.dumps({"machine": machine, "runs": runs, "events": events, "commands": commands, "connections": connections, "alone": alone, "journal": journal, "problems": problems}))
'''


def project(me, workspace, name, config, images):
    """A new project with these services: its production, and its services by their names."""
    made = me.call("POST", f"/v1/workspaces/{workspace}/projects", {"name": name})
    production = next(e for e in me.call("GET", f"/v1/projects/{made['id']}/environments")["data"] if e["kind"] == "production")
    place = f"/v1/environments/{production['id']}"
    source = {"type": "images", "images": images, "config": config, "migrations": []}
    apps.deployed(me, me.call("POST", f"{place}/deployments", {"source": source})["id"])
    return place, {s["service_name"]: s["service_id"] for s in me.call("GET", f"{place}/services")["data"]}


def instance_of(service):
    return apps.platform(f"SELECT id FROM instances WHERE service_id = '{service}' ORDER BY created_at DESC LIMIT 1")


def measure(state_path, out_path):
    state = json.load(open(state_path))
    me, workspace, rounds = apps.owner(state), state["workspace"], int(os.environ.get("ROUNDS") or 10)
    # As many as fit onto the smallest server.
    place, services = project(me, workspace, "First line", WEB + "".join(JOB % n for n in range(4)), {n: IMAGE for n in ("web", "j0", "j1", "j2", "j3")})
    time.sleep(20)  # the server has nothing else to do any more
    asked = {
        "host": drive.CONSOLE.removeprefix("https://"), "edge": os.environ["EDGE"], "rounds": rounds, "says": SAYS,
        "cookie": "; ".join(f"{c.name}={c.value}" for c in me.jar), "web": [place, services["web"], instance_of(services["web"])],
        "jobs": [[place, services[f"j{n}"], instance_of(services[f"j{n}"])] for n in range(4)],
    }
    line = ["ssh", "-i", os.environ["SSH_KEY"], "-p", "2222", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "LogLevel=ERROR", "-o", "ServerAliveInterval=20", "debian@127.0.0.1"]
    subprocess.run([*line, "sudo tee /root/first_line_there.py >/dev/null"], input=THERE, text=True, check=True)
    done = subprocess.run([*line, "sudo python3 -I -B /root/first_line_there.py"], input=json.dumps(asked), text=True, capture_output=True, timeout=5400)
    if done.returncode:
        raise SystemExit(f"it has not measured everything: {done.stderr[-3000:]}")
    with open(out_path, "w") as f:
        f.write(done.stdout)


# ---------------------------------------------------------------- the tables

# (what has just been done, where it is read, by which words)
STEPS = (
    ("the console has answered the call", "run", "answered"),
    ("the agent begins", "journal", "starting cron run"),
    ("its network is there", "journal", "creating app instance"),
    ("its files are there", "events", "/snapshot/prepare"),
    ("containerd knows the container", "events", "/containers/create"),
    ("the sandbox is there (its shim, `runsc create`)", "events", "/tasks/create"),
    ("its program has started (`runsc start`)", "events", "/tasks/start"),
    ("Python has printed", "run", "said"),
    ("the line lies on the server's disk", "run", "read"),
    ("the agent has seen its end", "events", "/tasks/exit"),
    ("the console says that it is over", "run", "over"),
)


def moment(text):
    """2026-12-27 13:40:50.123456789 +0000 UTC, as seconds."""
    import calendar
    day, clock = text.split()[:2]
    whole, _, rest = clock.partition(".")
    return calendar.timegm(time.strptime(f"{day} {whole}", "%Y-%m-%d %H:%M:%S")) + float(f"0.{rest or 0}")


def marks(run, d):
    """When each step was over, in milliseconds after the call; None where nothing says it."""
    from_to, out = (run["sent"], (run["over"] or run["sent"] + 20) + 0.1), []
    for _, where, words in STEPS:
        if where == "run":
            at = run[words]
        elif where == "journal":
            at = next((t for t, _, m in d["journal"] if from_to[0] <= t <= from_to[1] and words in m and run["instance"] in m), None)
        else:
            lines = (e for e in d["events"] if f" {words} " in e and run["instance"] in e)
            at = next((t for t in map(moment, lines) if from_to[0] <= t <= from_to[1]), None)
        out.append(None if at is None else (at - run["sent"]) * 1000)
    return out


def middle(numbers):
    return f"{statistics.median(numbers):.0f}" if numbers else "–"


def report(path):
    d = json.load(open(path))
    m = d["machine"]
    print(f"## The first line of a program: {m['memory_mib']} MiB, {m['processors']} × {m['processor']}, kernel {m['kernel']}, {m['runsc']}\n")
    kinds = list(dict.fromkeys(r["kind"] for r in d["runs"]))
    print("| ms after the call (median; slowest) | " + " | ".join(f"{k} ({sum(r['kind'] == k for r in d['runs'])})" for k in kinds) + " |")
    print("| --- |" + " --- |" * len(kinds))
    found = {k: [marks(r, d) for r in d["runs"] if r["kind"] == k] for k in kinds}
    for i, (what, _, _) in enumerate(STEPS):
        cells = []
        for k in kinds:
            there = [r[i] for r in found[k] if r[i] is not None]
            cells.append(f"{middle(there)}; {max(there):.0f}" if there else "–")
        print(f"| {what} | " + " | ".join(cells) + " |")
    print("\nWas containerd awake before: " + ", ".join(f"{k}: {sum(r['awake'] for r in d['runs'] if r['kind'] == k)} of {len(found[k])}" for k in kinds))
    print("\n| A command in a container that runs, ms after the call (median; slowest) | printed | answered |\n| --- | --- | --- |")
    for k in dict.fromkeys(c["kind"] for c in d["commands"]):
        those = [c for c in d["commands"] if c["kind"] == k]
        said, answered = ([(c[w] - c["sent"]) * 1000 for c in those] for w in ("said", "answered"))
        print(f"| {k} ({len(those)}) | {middle(said)}; {max(said):.0f} | {middle(answered)}; {max(answered):.0f} |")
    those = {name: [c[name] * 1000 for c in d["connections"]] for name in ("kept", "connect", "new")}
    if d["connections"]:
        print(f"\nAn answer of an app after a pause of 1.5 s, ms (median; slowest of {len(d['connections'])}): "
              + ", ".join(f"{words} {statistics.median(those[name]):.2f}; {max(those[name]):.2f}" for name, words in (
                  ("kept", "over the connection that was kept"), ("new", "over a new one"), ("connect", "of it until it was open"))))
    print("\n| The runtime alone, ms (median; slowest) | gVisor: line | gVisor: over | runc: line | runc: over |\n| --- | --- | --- | --- | --- |")
    for what in dict.fromkeys(a["what"] for a in d["alone"]):
        cells = []
        for runtime in ("gvisor", "runc"):
            for w in ("line", "whole"):
                n = [a[w] * 1000 for a in d["alone"] if a["what"] == what and a["runtime"] == runtime and a[w] is not None]
                cells.append(f"{middle(n)}; {max(n):.0f}" if n else "–")
        print(f"| {what} | " + " | ".join(cells) + " |")
    print(f"\nLines that were missed: {sum(r['said'] is None for r in d['runs'])} of {len(d['runs'])}.")
    if d["problems"]:
        print("\nNot measured:\n\n```\n" + "\n".join(d["problems"]) + "\n```")
        sys.exit(1)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    if sys.argv[1] == "report":
        report(sys.argv[2])
    else:
        apps.names_lead_to_the_edge()
        measure(*sys.argv[1:])
