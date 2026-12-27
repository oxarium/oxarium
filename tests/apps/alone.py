#!/usr/bin/env python3
"""Nextcloud with a limit of 256 MiB and nobody who sends it large files: whether it ends for its own memory, and when.

    alone.py STATE.json OUT.jsonl COMPOSE_DIR [AGENT]

COMPOSE_DIR: a checkout of oxarium/apps. AGENT: another oxarium-node, which takes the place of the installed one first.

As in proof.py after its last restart: the container has started again, eight people send it a form at the same time, and then
somebody asks for its status twice a second. ROUNDS times, each until it has ended or MINUTES are over. Every five seconds
what the container keeps itself, how many processes it has and what is left to it; and when it ends, who has ended it: the
kernel (memory.events) or the agent (its log).
"""
import http.client
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "one-server")]
import apps  # noqa: E402
import drive  # noqa: E402
import large_files  # noqa: E402
import proof  # noqa: E402
from large_files import on_server  # noqa: E402

ROUNDS, MINUTES = int(os.environ.get("ROUNDS") or 1), int(os.environ.get("MINUTES") or 16)
FORM = {"Content-Type": "application/x-www-form-urlencoded"}

# One line for each look: seconds, MiB that it keeps itself, MiB of files, memory.high and memory.max in MiB, processes, and
# how often the kernel has ended something of it.
LOOK = r"""
import glob, os, sys, time
KEEPS = ("anon", "shmem", "slab_unreclaimable", "kernel_stack", "pagetables", "percpu", "sock")
def read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""
def pairs(text):
    return {l.split()[0]: int(l.split()[1]) for l in text.splitlines() if len(l.split()) == 2 and l.split()[1].isdigit()}
began = time.time()
stop = "/run/alone-over"
while not os.path.exists(stop) and time.time() < began + 1500:
    for folder in glob.glob(f"/sys/fs/cgroup/oxarium/i-{sys.argv[1]}-g*"):
        stat, events = pairs(read(folder + "/memory.stat")), pairs(read(folder + "/memory.events"))
        if stat:
            mib = lambda name: (int(v) >> 20) if (v := read(folder + "/" + name).strip()).isdigit() else v
            print(round(time.time() - began, 1), sum(stat.get(k, 0) for k in KEEPS) >> 20, (stat.get("file", 0) - stat.get("shmem", 0)) >> 20,
                  mib("memory.high"), mib("memory.max"), len(read(folder + "/cgroup.procs").split()), events.get("oom_kill", 0),
                  " ".join(f"{k}:{stat.get(k, 0) >> 20}" for k in KEEPS[:3]), flush=True)
    time.sleep(0.5)
os.path.exists(stop) and os.remove(stop)
"""


def agent_said(instance, began):
    """What the agent has written about this instance, and about nobody else."""
    said = []
    for line in on_server(f"journalctl -u oxarium-node --no-pager -o cat --since @{began:.0f} | grep {instance} || true").splitlines():
        try:
            line = json.loads(line)
        except ValueError:
            continue
        if line.get("level") in ("WARN", "ERROR") or "room" in line.get("message", "") or "started" in line.get("message", ""):
            said.append(f"{line['timestamp'][11:23]} {line['message']}" + (f" ({line['mib']} MiB)" if "mib" in line else ""))
    return said[:12]


def one(out, app, agent, n):
    was = app.main()
    began = time.time()
    on_server(f"for one in /sys/fs/cgroup/oxarium/i-{was['id']}-g*; do echo 1 > $one/cgroup.kill; done")
    drive.wait("another start", lambda: app.main()["restarts"] > was["restarts"], 300, 1)
    drive.wait("its page", app.there, 300, 1)
    # The connections to the container that was ended are gone then (30 s without a request).
    time.sleep(35)
    on_server("rm -f /run/alone-over")
    began_again, before = time.time(), app.main()["restarts"]
    looks = subprocess.Popen(
        ["ssh", "-i", os.environ["SSH_KEY"], "-p", "2222", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR",
         "debian@127.0.0.1", "sudo", "python3", "-", was["id"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    looks.stdin.write(LOOK)
    looks.stdin.close()
    # Else communicate would close it once more, and fail.
    looks.stdin = None
    time.sleep(3)
    forms = [status for status, *_ in proof.at_once(8, lambda: proof.ask(app.host, "POST", "/status.php", "a=1", FORM))]
    sent = round(time.time() - began_again, 1)
    asked, unanswered, slowest, ended = 0, [], 0.0, None
    while time.time() < began_again + MINUTES * 60:
        at = time.monotonic()
        try:
            status = app.ask("GET", "/status.php", timeout=10)[0]
        except (OSError, http.client.HTTPException) as error:
            status = type(error).__name__
        took = time.monotonic() - at
        asked, slowest = asked + 1, max(slowest, took)
        if status != 200:
            unanswered.append([round(time.time() - began_again, 1), status, round(took, 1)])
        if asked % 10 == 0 and app.main()["restarts"] > before:
            ended = round(time.time() - began_again, 1)
            break
        time.sleep(max(0.0, 0.5 - took))
    time.sleep(5)
    on_server("touch /run/alone-over")
    seen = [line.split(None, 7) for line in looks.communicate(timeout=60)[0].splitlines()]
    most = max(range(len(seen)), key=lambda i: int(seen[i][1])) if seen else 0
    out.say(what="nextcloud alone", agent=agent, n=n, forms=forms, forms_sent_at=sent, ended_after_s=ended, asked=asked, unanswered=unanswered[:8],
            slowest_s=round(slowest, 2), last_exit=[(i["restarts"], i["last_exit"]) for i in app.services()[app.slug]["instances"]],
            killed_by_the_kernel=large_files.killed(began_again), agent_said=agent_said(was["id"], began),
            # Seconds, own, files, high, max, processes, ended by the kernel, and what the own memory is.
            each_half_minute=[s for i, s in enumerate(seen) if i % 60 == 0], toward_its_most=seen[max(0, most - 12):most + 8])


def main():
    state_path, out_path, folder, *agent = sys.argv[1:]
    apps.names_lead_to_the_edge()
    state, out = json.load(open(state_path)), large_files.Out(out_path)
    me, workspace = apps.owner(state), state["workspace"]
    if agent:
        with open(agent[0], "rb") as f:
            subprocess.run(["ssh", "-i", os.environ["SSH_KEY"], "-p", "2222", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                            "-o", "LogLevel=ERROR", "debian@127.0.0.1", "sudo tee /usr/local/bin/oxarium-node.new >/dev/null"], stdin=f, check=True)
        on_server("chmod 0755 /usr/local/bin/oxarium-node.new && mv /usr/local/bin/oxarium-node.new $(readlink -f /usr/local/bin/oxarium-node) && "
                  "systemctl restart oxarium-node && sleep 15 && systemctl is-active oxarium-node")
    which = "the one that is tried" if agent else "v0.1.1"
    out.say(what="the server", agent=which, said=on_server("uname -r; free -m | sed -n 2p"))
    app = proof.patiently(proof.App, me, workspace, "nextcloud", folder)
    app.ready()
    for n in range(ROUNDS):
        large_files.attempt(out, f"nextcloud alone, {n}", one, out, app, which, n)
    with open(out_path) as f:
        sys.exit(1 if any("error" in json.loads(line) for line in f) else 0)


if __name__ == "__main__":
    main()
