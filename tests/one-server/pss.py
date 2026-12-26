#!/usr/bin/env python3
"""Samples the memory of every process on the machine every 5 seconds, grouped by service.

Runs inside the measured machine as root and writes one JSON line per sample:
  python3 pss.py OUT.jsonl
Stops on SIGTERM. (`--once` prints one sample, `--cpu` the CPU time that each service has used, how long its CPU cap
held it back, and the machine's TCP counters; `--net` everything the machine counts about connections.) The measure is PSS (`Pss:` of /proc/<pid>/smaps_rollup): a page shared by
several processes is split between them, so the numbers of all groups add up to the machine's
use. Each group is all the processes of one service, found by their cgroup and executable:

  platform: control plane, its Postgres, containerd, node agent, HTTP router, Postgres router
  apart:    the storage of the backups on this machine, the containers the agent runs (each in the cgroup
            /oxarium/<container id>, its gVisor sandbox too; named by the program of its OCI
            spec: Postgres is a database, the user's app, anything else), the runtime shims, the
            system (systemd, journald, sshd, ...) and this sampler itself
"""
import ctypes
import json
import os
import signal
import sys
import time

INTERVAL = 5.0
PLATFORM = ["backend", "postgres", "containerd", "node", "http_router", "router"]
running = True


def stop(*_):
    global running
    running = False


def read(path):
    try:
        with open(path, "rb") as f:
            return f.read().decode("utf-8", "replace")
    except OSError:
        return None


PARTS = {"Pss:": "pss", "Pss_Anon:": "anon", "Pss_File:": "file", "Pss_Shmem:": "shmem"}
PART_NAMES = ("anon", "file", "shmem")


def pss_kib(pid):
    """PSS and its three parts (KiB): anon is heap and stacks (the kernel cannot drop it without
    swap), file is mapped files, mostly program code (it can be dropped and read again), shmem
    is shared memory (Postgres' shared buffers)."""
    text = read(f"/proc/{pid}/smaps_rollup")
    if not text:
        return None
    out = {}
    for line in text.splitlines():
        key = line.split(" ", 1)[0]
        if key in PARTS:
            out[PARTS[key]] = int(line.split()[1])
    return out if "pss" in out else None


def group(pid, me):
    if pid == me:
        return "sampler"
    cgroup = (read(f"/proc/{pid}/cgroup") or "").strip().split("::", 1)[-1]
    try:
        exe = os.path.basename(os.readlink(f"/proc/{pid}/exe"))
    except OSError:
        exe = ""
    # The routers run directly on runc in the agent's own cgroups: known by their binary.
    if exe == "oxarium-http-router":
        return "http_router"
    if exe == "oxarium-router":
        return "router"
    if cgroup.endswith("/oxarium-backend.service"):
        return "backend"
    if "/postgresql@" in cgroup:
        return "postgres"
    if cgroup.endswith("/containerd.service") and exe == "containerd":
        return "containerd"
    if cgroup.endswith("/oxarium-node.service") and exe.startswith("oxarium-node"):
        return "node"
    if cgroup.endswith("/oxarium-storage.service"):
        return "storage"
    if cgroup.endswith("/oxarium-analytics.service"):
        return "analytics_full"
    # The agent puts each container in /oxarium/<container id> (its sandbox too, with gVisor).
    if cgroup.startswith("/oxarium/"):
        return container_kind(cgroup.split("/")[2])
    if exe.startswith("containerd-shim") or exe.startswith("runsc") or exe == "runc":
        return "shims"
    return "system"


# Services of one process each, whose own program file is split by what its pages hold.
SINGLE = ("backend", "containerd", "node", "http_router", "router")
# Those that run all the time. containerd stops when nothing needs it, the storage and the analytics too.
ALWAYS = ("backend", "postgres", "node", "http_router", "router")


def program_kib(pid):
    """PSS of the process's own program file (KiB), by what the pages hold: `code` (executable),
    `rodata` (read-only, never written: constants, strings, unwind tables), `relocated` (pages
    of the file the process wrote: data relocated at start, then made read-only by RELRO, and
    writable data it changed; these are anonymous copies), `data` (writable, still the file's).
    Ordering the code by what runs helps only where `code` is the larger part."""
    try:
        exe = os.readlink(f"/proc/{pid}/exe").removesuffix(" (deleted)")
    except OSError:
        return None
    out = dict.fromkeys(("code", "rodata", "relocated", "data"), 0)
    mine, pss, anon, mode = False, 0, 0, ""

    def add():
        if not mine:
            return
        own = max(0, pss - anon)
        if "x" in mode:
            out["code"] += own
        elif "w" in mode:
            out["data"] += own
        else:
            out["rodata"] += own
        out["relocated"] += anon

    for line in (read(f"/proc/{pid}/smaps") or "").splitlines():
        head = line.split()
        if not head:
            continue
        if "-" in head[0] and not head[0].endswith(":"):
            add()
            mode = head[1] if len(head) > 1 else ""
            path = line.split(None, 5)[5].strip() if len(head) > 5 else ""
            mine, pss, anon = path.removesuffix(" (deleted)") == exe, 0, 0
        elif head[0] == "Pss:":
            pss = int(head[1])
        elif head[0] == "Anonymous:":
            anon = int(head[1])
    add()
    return out


KINDS = {}


def container_kind(cid):
    """What a container runs, from the program in its OCI spec (containerd's bundle)."""
    if cid not in KINDS:
        spec = read(f"/run/containerd/io.containerd.runtime.v2.task/oxarium/{cid}/config.json")
        try:
            args = json.loads(spec)["process"]["args"] if spec else []
        except (ValueError, KeyError, TypeError):
            args = []
        program = os.path.basename(args[0]) if args else ""
        if program in ("oxarium-pg-entry", "postgres"):
            KINDS[cid] = "user_database"
        elif "/app/app.py" in args:
            KINDS[cid] = "user_app"
        else:
            KINDS[cid] = "other_container"
    return KINDS[cid]


def meminfo():
    out = {}
    for line in (read("/proc/meminfo") or "").splitlines():
        key, _, rest = line.partition(":")
        if key in ("MemTotal", "MemAvailable", "MemFree", "Cached", "SwapTotal"):
            out[key] = int(rest.split()[0])
    for line in (read("/proc/vmstat") or "").splitlines():
        if line.startswith("oom_kill "):
            out["oom_kill"] = int(line.split()[1])
    return out


def parent(pid):
    return int((read(f"/proc/{pid}/stat") or ") ? 0").rsplit(")", 1)[1].split()[1])


def postgres_role(pid):
    """What a process of the control-plane Postgres does, from its title: `checkpointer`,
    `walwriter`, ...; every connection of a client is `connection`; the parent is `postmaster`."""
    title = (read(f"/proc/{pid}/cmdline") or "").replace("\0", " ").strip()
    if not title.startswith("postgres: "):
        return "postmaster"
    words = title.removeprefix("postgres: ").strip()
    known = ("checkpointer", "background writer", "walwriter", "autovacuum launcher", "autovacuum worker",
             "logical replication launcher", "io worker", "archiver")
    return next((k for k in known if k in words), "connection")


def sample(me):
    groups, parts, counts, pg, program, always = {}, {}, {}, [], {}, {}
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        pid = int(name)
        kib = pss_kib(pid)
        if kib is None:  # kernel threads, or gone meanwhile
            continue
        g = group(pid, me)
        groups[g] = groups.get(g, 0) + kib["pss"]
        p = parts.setdefault(g, dict.fromkeys(PART_NAMES, 0))
        for k in p:
            p[k] += kib.get(k, 0)
        counts[g] = counts.get(g, 0) + 1
        if g == "postgres":
            pg.append({"role": postgres_role(pid), **{k: kib.get(k, 0) for k in PART_NAMES}})
        if g in ALWAYS:
            always.setdefault(g, {})[pid] = parent(pid)
        if g in SINGLE and (own := program_kib(pid)):
            mine = program.setdefault(g, dict.fromkeys(own, 0))
            for k, v in own.items():
                mine[k] += v
    return {"t": time.time(), "kib": groups, "parts_kib": parts, "processes": counts, "postgres": pg,
            "program_kib": program, "mem": meminfo(),
            # The process that systemd or the agent started, without those that it started itself.
            "always": {g: sorted(pid for pid, up in own.items() if up not in own) for g, own in always.items()}}


def page_out(me, exact):
    """Drops the program code of the platform's single-process services from memory: what their work
    needs comes back from the disk, what only their start needed stays away. Postgres' processes
    share their code, and the kernel leaves shared pages alone. Data is never dropped.

    `exact`: from then on the kernel maps only the page that was needed, not the 15 around it, so
    that what comes back is the code that really runs (a machine's own setting is 64 KiB)."""
    if exact:
        with open("/sys/kernel/debug/fault_around_bytes", "w") as f:
            f.write("4096")
    libc = ctypes.CDLL(None, use_errno=True)
    process_madvise, madv_pageout = 440, 21

    class Range(ctypes.Structure):
        _fields_ = [("base", ctypes.c_void_p), ("length", ctypes.c_size_t)]

    for name in filter(str.isdigit, os.listdir("/proc")):
        pid = int(name)
        g = group(pid, me)
        if g not in ("backend", "containerd", "node", "http_router", "router"):
            continue
        before, refused, fd = pss_kib(pid), 0, os.pidfd_open(pid)
        for line in (read(f"/proc/{pid}/maps") or "").splitlines():
            where, mode, _, _, inode = line.split(None, 5)[:5]
            if inode == "0" or "w" in mode:
                continue
            start, end = (int(x, 16) for x in where.split("-"))
            piece = Range(start, end - start)
            done = libc.syscall(process_madvise, fd, ctypes.byref(piece), ctypes.c_size_t(1), madv_pageout, 0)
            refused += done < 0
        os.close(fd)
        print(json.dumps({"service": g, "before_kib": before, "after_kib": pss_kib(pid), "ranges_refused": refused}))


def counters(path, wanted):
    """Counters of the kernel as `nstat` reads them: a line of names and a line of numbers for each of the groups."""
    out, lines = {}, (read(path) or "").splitlines()
    for names, values in zip(lines[::2], lines[1::2]):
        if names.split(":", 1)[0] == wanted:
            out.update(zip(names.split()[1:], map(int, values.split()[1:])))
    return out


def conntrack():
    """What the firewall's table of connections has counted, all CPUs together (one line per CPU, in hex)."""
    lines = (read("/proc/net/stat/nf_conntrack") or "").splitlines()
    return {
        name: sum(int(line.split()[i], 16) for line in lines[1:])
        for i, name in enumerate(lines[0].split() if lines else [])
        if name != "entries"  # the whole table's, said once for each CPU
    }


def tcp_counters():
    """What says that packets were lost or connections had to wait, since the machine started."""
    out = {}
    for path, kind, wanted in (("/proc/net/snmp", "Tcp", ("RetransSegs", "OutSegs", "ActiveOpens")),
                               ("/proc/net/netstat", "TcpExt", ("TCPTimeouts", "ListenDrops", "TCPMemoryPressures"))):
        found = counters(path, kind)
        out.update({f"tcp_{name}": found[name] for name in wanted if name in found})
    # The firewall's table of connections: what it had no room for.
    found = conntrack()
    out.update({f"conntrack_{name}": found[name] for name in ("insert_failed", "drop", "early_drop") if name in found})
    return out


STATES = ("ESTABLISHED", "SYN_SENT", "SYN_RECV", "FIN_WAIT1", "FIN_WAIT2", "TIME_WAIT", "CLOSE", "CLOSE_WAIT", "LAST_ACK",
          "LISTEN", "CLOSING", "SYN_RECV")


def http_router():
    """What the HTTP router says of itself (`overloaded`: requests it refused since it started)."""
    import socket  # not for the sampler, whose own memory is on the machine too

    try:
        with socket.create_connection(("127.0.0.1", 9480), timeout=5) as s:
            s.sendall(b"GET /healthz HTTP/1.1\r\nhost: localhost\r\nconnection: close\r\n\r\n")
            answer = b"".join(iter(lambda: s.recv(65536), b""))
        return json.loads(answer.split(b"\r\n\r\n", 1)[1])
    except (OSError, ValueError, IndexError) as error:
        return {"error": str(error)}


def firewall():
    """The packets that each rule of the firewall has dropped, where it counts them, by the rule's comment."""
    import subprocess  # not for the sampler either

    try:
        nft = subprocess.run(["nft", "-j", "list", "ruleset"], capture_output=True, text=True, timeout=10)
        if nft.returncode:
            return {"error": nft.stderr.strip()[:300]}
        rules = [entry["rule"] for entry in json.loads(nft.stdout)["nftables"] if "rule" in entry]
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        return {"error": f"{type(error).__name__}: {error}"}
    out = {}
    for rule in rules:
        parts = {name: value for part in rule.get("expr", []) if isinstance(part, dict) for name, value in part.items()}
        if "counter" in parts and ("drop" in parts or "reject" in parts):
            name = rule.get("comment") or f"{rule['table']} {rule['chain']} {rule['handle']}"
            out[name] = out.get(name, 0) + parts["counter"]["packets"]
    return out


def net():
    """What the machine has counted about connections since it started, and how they stand now: the kernel's TCP
    counters, the firewall's table of connections and what its rules dropped, the sockets (`edge`: those on
    443, by state), packets dropped at network cards, and the HTTP router's own word."""
    edge = {}
    for path in ("/proc/net/tcp", "/proc/net/tcp6"):
        for line in (read(path) or "").splitlines()[1:]:
            _, local, _, state = line.split()[:4]
            if local.endswith(":01BB"):
                name = STATES[int(state, 16) - 1]
                edge[name] = edge.get(name, 0) + 1
    sockets = next((line.split()[1:] for line in (read("/proc/net/sockstat") or "").splitlines() if line.startswith("TCP:")), [])
    dropped = {}
    for line in (read("/proc/net/dev") or "").splitlines()[2:]:
        card, _, numbers = line.partition(":")
        received, sent = int(numbers.split()[3]), int(numbers.split()[11])
        if received or sent:
            dropped[card.strip()] = {"received": received, "sent": sent}
    limit = "/proc/sys/net/netfilter/nf_conntrack_"
    print(json.dumps({
        "t": time.time(),
        "tcp": {**counters("/proc/net/snmp", "Tcp"), **counters("/proc/net/netstat", "TcpExt")},
        "conntrack": conntrack(),
        "firewall": firewall(),
        "table": {name: int(read(limit + name) or 0) for name in ("count", "max")},
        "sockets": dict(zip(sockets[::2], map(int, sockets[1::2]))),
        "edge": edge,
        "dropped": dropped,
        "http_router": http_router(),
    }))


def cpu(me):
    """The CPU time each group has used so far, in microseconds, from the counters of its cgroups:
    they keep what processes that are gone have used (a closed Postgres connection). `throttled_*` is
    how long the group's threads stood still because its cap was used up."""
    groups = {}
    for name in filter(str.isdigit, os.listdir("/proc")):
        g = group(int(name), me)
        path = (read(f"/proc/{name}/cgroup") or "").strip().split("::", 1)[-1]
        if path and g not in ("system", "sampler"):
            groups.setdefault(g, set()).add(path)
    used = {}
    for g, paths in groups.items():
        for path in paths:
            stat = read(f"/sys/fs/cgroup{path}/cpu.stat") or ""
            used[g] = used.get(g, 0) + sum(int(line.split()[1]) for line in stat.splitlines() if line.startswith("usage_usec "))
            still = sum(int(line.split()[1]) for line in stat.splitlines() if line.startswith("throttled_usec "))
            used[f"throttled_{g}"] = used.get(f"throttled_{g}", 0) + still
    # All CPUs of the machine, the kernel's work for the network included.
    ticks = [int(x) for x in (read("/proc/stat") or "cpu 0 0 0 0 0").splitlines()[0].split()[1:9]]
    tick = 1_000_000 // os.sysconf("SC_CLK_TCK")
    used["machine_busy"] = (sum(ticks) - ticks[3] - ticks[4]) * tick
    used["machine_steal"] = ticks[7] * tick if len(ticks) > 7 else 0
    print(json.dumps({**used, **tcp_counters()}))


def main():
    me = os.getpid()
    if sys.argv[1:2] == ["--page-out"]:
        return page_out(me, exact=sys.argv[2:] == ["--exact"])
    if sys.argv[1:] == ["--cpu"]:
        return cpu(me)
    if sys.argv[1:] == ["--net"]:
        return net()
    if sys.argv[1:] == ["--once"]:
        return print(json.dumps(sample(me)))
    signal.signal(signal.SIGTERM, stop)
    with open(sys.argv[1], "a", buffering=1) as out:
        next_at = time.monotonic()
        while running:
            out.write(json.dumps(sample(me)) + "\n")
            next_at += INTERVAL
            time.sleep(max(0.0, next_at - time.monotonic()))


if __name__ == "__main__":
    main()
