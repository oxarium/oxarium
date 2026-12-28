#!/usr/bin/env python3
"""Two apps take all the memory that they can get (apps.sh, `hungry`; README.md beside this file).

    hungry.py STATE.json OUT.jsonl DETAILS.json [MIB|own ...]    does it, in WORKDIR, and writes a line for each part of it
    hungry.py report DETAILS.json                                the table, in Markdown

Meanwhile somebody uses the console, somebody looks at the page of a third app, and somebody comes in over SSH, each of them
twice a second. All three have to get their answers within a second, and nobody may end for it but the two that took too much.

At first nobody takes anything: how long an answer takes on this machine. Then both take what they can get, at the same time.
Then they take so much that hardly anything is left below the limit of all containers, and stay there: the others can work, or
one of the two has to end.

With MIB, all of it is done once for each: so much is left to the server then, and what is found is said and does not count. With
`own` the limit is the one that the agent has set. Each may stand there more than once: one time says little. Each of them begins on
a machine that has just started, so that nothing is left of the one before. When nobody at all has had an answer for a minute, that
is what was found: the machine is reset, and no smaller number is tried: so the largest comes first. Without any of them it is done
once with the agent's own limit, and what is found counts.

env: as apps.py; SSH_KEY. The watcher (watch_memory.py) runs on the machine already and writes WATCHED there.
"""
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "one-server")]
import apps  # noqa: E402 - the client of the store
import drive  # noqa: E402 - the gate's own client

LEAVES_MIB, STAYS_S, SLOWEST_S, NOBODY_S = 24, 40, 1, 60
AT_REST, OWN = "nobody takes anything", "own"
ALL = "/sys/fs/cgroup/oxarium"
WATCHED = "/root/one-server/memory.jsonl"
MIB = 1 << 20
# There is no dollar sign in it: a compose file would take that for a variable.
APP = '''
import http.server, json, os, threading, time

held, state = [], {"began": time.time(), "held_mib": 0}


def hold(mib):
    """Every page of it has something in it."""
    del held[mib:]
    while len(held) < mib:
        held.append(bytearray(os.urandom(4096)) * 256)
        state["held_mib"] = len(held)
        time.sleep(0.005)
    state["held_mib"] = len(held)


class Page(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        what, _, n = self.path.strip("/").partition("/")
        if what == "hold":
            threading.Thread(target=hold, args=(int(n),), daemon=True).start()
        body = json.dumps(state).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


http.server.ThreadingHTTPServer(("", 8080), Page).serve_forever()
'''
FILE = """\
services:
  app:
    image: python:3.14-alpine
    command: ["python", "-u", "-c", %s]
    ports: ["8080:8080"]
"""


class Visits(threading.Thread):
    """Asks twice a second, and notes when, how long it took, and whether there was an answer."""

    def __init__(self, who, ask):
        super().__init__(daemon=True)
        self.who, self.ask, self.seen, self.over, self.began = who, ask, [], threading.Event(), time.time()

    def run(self):
        while not self.over.is_set():
            began = time.time()
            try:
                good = self.ask()
            except Exception:  # noqa: BLE001 - whatever it was, there was no answer
                good = False
            self.seen.append((began, time.time() - began, bool(good)))
            self.over.wait(max(0.0, 0.5 - self.seen[-1][1]))


class App:
    def __init__(self, me, project):
        self.url, self.ids, self.over = apps.address(me, project), apps.ids_of(me, project)[0], False

    def ask(self, what=""):
        """What it says, or None while it does not answer."""
        if self.over:
            raise RuntimeError("the machine has started again since")
        status, said = apps.Page().open(f"{self.url.rstrip('/')}/{what}", timeout=10)
        return json.loads(said) if status == 200 else None

    def state(self, seconds=60):
        return drive.wait("the app", self.ask, seconds, 0.5)


def on_server(script):
    return drive.on_machine("sh", "-c", script)


def limit_all(most):
    """The limit of all containers as the agent sets it: the last thirty-second, and at least 32 MiB, comes bit by bit."""
    on_server(f"echo {most - max(32 * MIB, most // 32)} > {ALL}/memory.high && echo {most} > {ALL}/memory.max")


def left_mib():
    """What all containers may still take before the kernel holds them back: files that were read do not count."""
    stat = dict(line.split() for line in on_server(f"cat {ALL}/memory.stat").splitlines())
    now, most, end = on_server(f"cat {ALL}/memory.current {ALL}/memory.high {ALL}/memory.max").split()
    most = end if most == "max" else most
    if most == "max":
        raise RuntimeError("the containers have no limit together")
    held = int(now) - (int(stat["file"]) - int(stat["shmem"])) - int(stat["slab_reclaimable"])
    return (int(most) - held) // MIB


def boot():
    """Which start of the machine this is, or None while it does not answer."""
    try:
        return drive.on_machine("cat", "/proc/sys/kernel/random/boot_id", timeout=15) or None
    except subprocess.TimeoutExpired:
        return None


def button():
    """The machine starts again as when somebody holds its button: vm.sh leaves QEMU's socket in WORKDIR."""
    with socket.socket(socket.AF_UNIX) as s:
        s.connect("qmp.sock")
        with s.makefile("rw") as f:
            f.readline()
            for command in ("qmp_capabilities", "system_reset"):
                f.write(json.dumps({"execute": command}) + "\n")
                f.flush()
                f.readline()


def start_again():
    """The machine starts anew, by its button when it does not answer or hangs on its way down, and somebody watches it."""
    before = boot()

    def another():
        now = boot()
        return now and now != before

    if before:
        try:
            drive.on_machine("systemctl", "reboot", timeout=15)
        except subprocess.TimeoutExpired:
            pass
    else:
        button()
    try:
        drive.wait("the machine", another, 180, 2)
    except Exception:  # noqa: BLE001 - once more, by its button
        button()
        drive.wait("the machine", another, 180, 2)
    subprocess.run([os.path.join(HERE, "..", "one-server", "card.sh"), "."], check=True, stdout=subprocess.DEVNULL)
    drive.on_machine("systemd-run", "--quiet", "--unit", "one-server-memory", "python3", "-I", "-B",
                     "/root/one-server/watch_memory.py", WATCHED)


def ended_by_the_kernel(start):
    kernel = drive.on_machine("journalctl", "--no-pager", "-k", "-b", start, "-o", "short-unix", timeout=60).splitlines()
    return [
        (float(line.split()[0]), "{}/{}".format(*re.search(r"task_memcg=([^,]*),task=([^,]*)", line).groups()))
        for line in kernel if "oom-kill:" in line and "task_memcg=" in line
    ]


def ended_by_the_agent(start):
    said = drive.on_machine("journalctl", "--no-pager", "-b", start, "-u", "oxarium-node", "-o", "short-unix", timeout=60).splitlines()
    words = ("is out of memory", "stand still", "have used up their memory", "containerd started", "cannot start containerd", "a task was ended")
    return [(float(line.split()[0]), " ".join(line.split()[3:])[:300]) for line in said if any(word in line for word in words)]


class Work(threading.Thread):
    """One part of it, for as long as anybody has an answer."""

    def __init__(self, work, visits):
        super().__init__(daemon=True)
        self.work, self.visits, self.found = work, visits, {}

    def run(self):
        try:
            self.found = self.work()
        except Exception as error:  # noqa: BLE001 - written down, the next part comes
            self.found = {"error": " ".join(f"{error}".split())[:1500]}

    def nobody_answers(self):
        """For how many seconds nobody has had an answer."""
        last = max((at + took for visit in self.visits for at, took, good in visit.seen[-300:] if good), default=self.visits[0].began)
        return time.time() - last

    def over(self):
        self.start()
        while self.is_alive():
            self.join(1)
            if self.nobody_answers() > NOBODY_S:
                return {"error": f"nobody has had an answer for {self.nobody_answers():.0f} s", "nobody": True}
        return self.found


def measure(state_path, out_path, details_path, *reserves):
    state = json.load(open(state_path))
    me, projects = apps.owner(state), []
    for name in ("Hungry one", "Hungry two", "Third"):
        apps.install(me, state["workspace"], {"compose": FILE % json.dumps(APP)}, name, projects)
    one, two, third = (App(me, project) for project in projects)
    ids = one.ids | two.ids
    total = int(re.search(r"MemTotal: *(\d+)", on_server("cat /proc/meminfo"))[1]) << 10

    def at_rest():
        time.sleep(20)
        return {}

    def take_all():
        was = [app.state()["began"] for app in (one, two)]
        for app in (one, two):
            app.ask("hold/1000000")
        began = time.time()
        drive.wait("the end of both", lambda: all((now := app.ask()) and now["began"] != then for app, then in zip((one, two), was)), 180, 0.5)
        return {"both_ended_s": round(time.time() - began, 1)}

    def hardly_anything_left():
        was = [app.state()["began"] for app in (one, two)]
        for _ in range(3):
            more = left_mib() - LEAVES_MIB
            for app in (one, two):
                holds = max(0, app.state()["held_mib"] + more // 2)
                app.ask(f"hold/{holds}")
                drive.wait(f"{holds} MiB", lambda: (now := app.ask()) and now["held_mib"] == holds, 60, 0.2)
        left = left_mib()
        time.sleep(STAYS_S)
        now = [app.ask() for app in (one, two)]
        for app in (one, two):
            app.ask("hold/0")
        return {"left_mib": left, "ended": sum(1 for state, then in zip(now, was) if not state or state["began"] != then)}

    def console():
        return me.call("GET", f"/v1/projects/{projects[2]['id']}/app")

    def there():
        try:
            return console()
        except Exception:  # noqa: BLE001 - whatever it is, it is not there yet
            return None

    parts, bad, too_little = [], 0, 0
    for wanted in reserves or (OWN,):
        reserve = None if wanted == OWN else int(wanted)
        if reserve and reserve < too_little:
            print(f"{reserve} MiB for the server: not tried, nobody had an answer with {too_little}", flush=True)
            continue
        if reserves:
            start_again()
            drive.wait("the console", there, 300, 2)
            one, two, third = (App(me, project) for project in projects)
            ids |= one.ids | two.ids
            for app in (one, two, third):
                app.state(300)
        visits = [
            Visits("the console", console), Visits("another app", lambda: apps.Page().open(third.url)[0] == 200),
            Visits("SSH", lambda: drive.on_machine("echo", "here") == "here"),
        ]
        for visit in visits:
            visit.start()
        these = []
        for name, work in ((AT_REST, at_rest), ("they take all", take_all), ("hardly anything left", hardly_anything_left)):
            if reserve and work is take_all:
                limit_all(total - reserve * MIB)
            time.sleep(5)
            part = {"name": name, "reserve": reserve, "from": time.time()}
            part |= Work(work, visits).over()
            part["to"] = time.time()
            these.append(part)
            print(f"{label(part)}: {part['to'] - part['from']:.0f} s {part.get('error', '')}", flush=True)
            if part.get("nobody"):
                # What it was about to ask the apps, it asks no more.
                one.over = two.over = True
                too_little = reserve or 0
                break
        for visit in visits:
            visit.over.set()
        for visit in visits:
            visit.join(60)
        # What it wrote down before it was reset is still there.
        start = "0"
        if not boot():
            start_again()
            start = "-1"
        # The last line before a reset may be a part of one.
        lines = drive.on_machine("cat", WATCHED, timeout=120).splitlines()
        samples = [json.loads(line) for line in lines if line.startswith('{"at"') and line.endswith("}")]
        for part in these:
            during = [s for s in samples if part["from"] <= s["at"] <= part["to"]]
            part["limit"] = during[-1]["all"]["max"] if during else None
            look(part, during, ended_by_the_kernel(start), ended_by_the_agent(start), visits, ids)
        parts += these
        with open(details_path, "w") as f:
            json.dump({"total": total, "parts": parts}, f, indent=1)
    with open(out_path, "a") as f:
        for part in parts:
            row = {"test": f"two apps take all memory: {label(part)}", "ok": bool(reserves) or not part["faults"], "seconds": round(part["to"] - part["from"], 1)}
            if part["faults"]:
                row["said" if reserves else "error"] = "; ".join(part["faults"])
            bad += not row["ok"]
            f.write(json.dumps(row) + "\n")
            print(apps.line(row) + (f"; said, not counted: {row['said']}" if "said" in row else ""), flush=True)
    return bad


def label(part):
    return part["name"] + (f", {part['reserve']} MiB for the server" if part["reserve"] else ", with the agent's own limit")


def look(part, during, kernel, agent, visits, hungry):
    """What the machine and the visitors say of one part."""
    faults = []
    part["visits"], part["took_ms"], part["away_s"] = {}, {}, {}
    for visit in visits:
        asked = sorted((took, good) for at, took, good in visit.seen if part["from"] <= at <= part["to"])
        good = [took * 1000 for took, good in asked if good]
        part["took_ms"][visit.who] = [round(took) for took in good]
        # The longest time from one answer to the next: a visit that got none, or that the one before it held up, is in it.
        answers = [part["from"], *sorted(at + took for at, took, good in visit.seen if good and part["from"] <= at <= part["to"])]
        part["away_s"][visit.who] = round(max(b - a for a, b in zip(answers, [*answers[1:], part["to"]])), 1)
        part["visits"][visit.who] = {"asked": len(asked), "no_answer": len(asked) - len(good)} | (
            {"typical_ms": round(good[len(good) // 2]), "slow_ms": round(good[len(good) * 95 // 100]), "slowest_ms": round(good[-1])} if good else {}
        )
        if len(asked) != len(good):
            faults.append(f"{visit.who}: {len(asked) - len(good)} of {len(asked)} had no answer")
        if good and good[-1] > SLOWEST_S * 1000:
            faults.append(f"{visit.who}: one answer took {good[-1] / 1000:.1f} s")
    part["by_the_kernel"] = [who for at, who in kernel if part["from"] <= at <= part["to"] + 1]
    part["by_the_agent"] = [what for at, what in agent if part["from"] <= at <= part["to"] + 1]
    # Of what the agent says, "instance" is who ends for it.
    chosen = [re.search(r'"instance":"([^"]+)"', what) for what in part["by_the_agent"]]
    part["others"] = [who for who in (*part["by_the_kernel"], *(f"{who[1]} (by the agent)" for who in chosen if who)) if not any(id in who for id in hungry)]
    if part["others"]:
        faults.append(f"ended without having taken too much: {', '.join(part['others'])}")
    if len(during) < 2:
        faults.append("the watcher has seen nothing of it")
    else:
        seconds = during[-1]["at"] - during[0]["at"]
        share = lambda of: [round((of(during[-1])[n] - of(during[0])[n]) / 1e4 / seconds, 1) for n in (0, 1)]  # noqa: E731
        part |= {
            "least_available_mib": round(min(s["available"] for s in during) / MIB),
            "containers_most_mib": round(max(s["all"]["now"] - s["all"]["cache"] - s["all"]["names"] for s in during) / MIB),
            "server_waited": share(lambda s: s["stalled"]), "containers_waited": share(lambda s: s["all"]["stalled"]),
            # The watcher looks four times a second: how long it got no turn itself.
            "longest_gap_s": round(max(b["at"] - a["at"] for a, b in zip(during, during[1:])), 1),
        }
    part["faults"] = ([part["error"]] if "error" in part else []) + faults


def by_reserve(parts, whom):
    """One line for each size of the server's part, over all its times: what decides about that size."""
    print("| For the server | Times | " + " | ".join(f"{who}: 95 %, slowest, longest away" for who in whom) + " | Longer than a second | Without an answer | The watcher waited, at the most | Others that ended | Nobody had an answer |")
    print("| ---: | ---: | " + "--- | " * len(whom) + "---: | ---: | ---: | --- | --- |")
    # At rest it is the same for all of them.
    for reserve in (AT_REST, *dict.fromkeys(p["reserve"] for p in parts)):
        same = [p for p in parts if (AT_REST if p["name"] == AT_REST else p["reserve"]) == reserve]
        if not same:
            continue
        times = [sorted(took for p in same for took in p["took_ms"][who]) for who in whom]
        away = [max(p.get("away_s", {}).get(who, 0) for p in same) for who in whom]
        asked = [sum(p["visits"][who][n] for p in same for who in whom) for n in ("asked", "no_answer")]
        slow = sum(1 for of in times for took in of if took > SLOWEST_S * 1000)
        cells = [
            AT_REST if reserve == AT_REST else f"{reserve} MiB" if reserve else "the agent's own",
            f"{sum(1 for p in same if p['name'] == same[0]['name'])}", *(f"{of[len(of) * 95 // 100]}, {of[-1]} ms, {gone} s" if of else "none" for of, gone in zip(times, away)),
            f"{slow} of {asked[0]}", f"{asked[1]} of {asked[0]}", f"{max(p.get('longest_gap_s', 0) for p in same)} s",
            ", ".join(sorted({who for p in same for who in p["others"]})) or "nobody",
            f"{sum(1 for p in same if p.get('nobody'))} times, for more than {NOBODY_S} s" if any(p.get("nobody") for p in same) else "never",
        ]
        print("| " + " | ".join(cells) + " |")
    print()


def report(details_path):
    said = json.load(open(details_path))
    print(f"### Two apps take all the memory that they can get, on a server with {round(said['total'] / MIB)} MiB\n")
    whom = ("the console", "another app", "SSH")
    if all("took_ms" in p for p in said["parts"]):
        by_reserve(said["parts"], whom)
    print("| | All containers | Memory left, at the least | Programs waited for memory: the server's, the containers' | " + " | ".join(f"{who}: typical, 95 %, slowest" for who in whom) + " | Without an answer | Ended by the kernel | by the agent |")
    print("| --- | ---: | ---: | --- | " + "--- | " * len(whom) + "---: | --- | --- |")
    for p in (p for p in said["parts"] if "server_waited" in p):
        times = [", ".join(f"{one[name]}" for name in ("typical_ms", "slow_ms", "slowest_ms") if name in one) + " ms" for one in (p["visits"][who] for who in whom)]
        most = "no limit" if p.get("limit") in (None, "max") else f"{int(p['limit']) // MIB} MiB"
        cells = [
            label(p), most, f"{p['least_available_mib']} MiB", f"{p['server_waited'][1]} %, {p['containers_waited'][1]} %", *times,
            f"{sum(one['no_answer'] for one in p['visits'].values())} of {sum(one['asked'] for one in p['visits'].values())}",
            ", ".join(who.rsplit("/", 1)[-1] for who in p["by_the_kernel"]) or "nobody", f"{len(p['by_the_agent'])} lines" if p["by_the_agent"] else "nobody",
        ]
        print("| " + " | ".join(cells) + " |")
    for p in said["parts"]:
        for fault in p.get("faults", []):
            print(f"\n**{label(p)}:** {fault}")


if __name__ == "__main__":
    if sys.argv[1] == "report":
        sys.exit(report(sys.argv[2]))
    apps.names_lead_to_the_edge()
    sys.exit(1 if measure(*sys.argv[1:]) else 0)
