#!/usr/bin/env python3
"""Runs on the machine as root, for backups.py: twice a second what is left of its memory, who has how much, how long
programs had to wait for some, and whom the kernel has ended for it. One JSON line each.

    python3 watch_memory.py OUT.jsonl
"""
import glob
import json
import os
import sys
import time

GROUPS = ("/sys/fs/cgroup/oxarium/*", "/sys/fs/cgroup/system.slice/oxarium-*.service", "/sys/fs/cgroup/system.slice/containerd.service",
          "/sys/fs/cgroup/system.slice/system-postgresql.slice")


def read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def table(path):
    return {name.rstrip(":"): int(rest.split()[0]) for name, _, rest in (line.partition(" ") for line in read(path).splitlines()) if rest}


def stalled():
    """Microseconds since the start in which some program waited for memory, and in which all did."""
    lines = (line.rsplit("total=", 1) for line in read("/proc/pressure/memory").splitlines())
    return [int(total) for _, total in lines]


def sample():
    memory = table("/proc/meminfo")
    groups = {}
    for folder in (f for pattern in GROUPS for f in glob.glob(pattern)):
        now, most = read(f"{folder}/memory.current"), read(f"{folder}/memory.peak")
        if not now:
            continue
        parts = table(f"{folder}/memory.stat")
        groups[os.path.basename(folder)] = {
            "now": int(now), "most": int(most or now), "anon": parts.get("anon", 0), "file": parts.get("file", 0),
            "names": parts.get("slab_reclaimable", 0), "ended": table(f"{folder}/memory.events").get("oom_kill", 0),
        }
    return {
        "at": time.time(), "available": memory["MemAvailable"] << 10, "free": memory["MemFree"] << 10,
        "ended": table("/proc/vmstat").get("oom_kill", 0), "stalled": stalled(), "groups": groups,
    }


def main():
    with open(sys.argv[1], "a", buffering=1) as out:
        while True:
            out.write(json.dumps(sample()) + "\n")
            time.sleep(0.5)


if __name__ == "__main__":
    main()
