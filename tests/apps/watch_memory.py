#!/usr/bin/env python3
"""Runs on the machine as root, for backups.py, building.py and hungry.py: four times a second what is left of its memory, who has how much,
how long programs had to wait for some, and whom the kernel has ended for it; and, since the start, who had the processors for how
long and what the disk did. One JSON line each.

    python3 watch_memory.py OUT.jsonl
"""
import ctypes
import glob
import json
import os
import sys
import time

ALL = "/sys/fs/cgroup/oxarium"
# A backup's lie beside all the others since 0.2.0, and among them before. Here they have the same names.
HELPERS = f"{ALL}-disks-"
GROUPS = (f"{ALL}/*", f"{HELPERS}*", "/sys/fs/cgroup/system.slice/oxarium-*.service", "/sys/fs/cgroup/system.slice/containerd.service",
          "/sys/fs/cgroup/system.slice/system-postgresql.slice")


def read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def table(path):
    return {name.rstrip(":"): int(rest.split()[0]) for name, _, rest in (line.partition(" ") for line in read(path).splitlines()) if rest}


def stalled(path):
    """Microseconds since the start in which some program waited for that, and in which all did."""
    lines = (line.rsplit("total=", 1) for line in read(path).splitlines())
    return [int(total) for _, total in lines]


def disk():
    """Reads, bytes read, writes, bytes written, and the milliseconds in which it was busy."""
    for line in read("/proc/diskstats").splitlines():
        _, _, name, reads, _, sectors, _, writes, _, written, _, _, busy, *_ = line.split()
        if name == "vda":
            return [int(reads), int(sectors) * 512, int(writes), int(written) * 512, int(busy)]
    return []


def sample():
    memory = table("/proc/meminfo")
    groups = {}
    for folder in (f for pattern in GROUPS for f in glob.glob(pattern)):
        now, most = read(f"{folder}/memory.current"), read(f"{folder}/memory.peak")
        if not now:
            continue
        parts = table(f"{folder}/memory.stat")
        groups[os.path.basename(folder.replace(HELPERS, f"{ALL}/disks-"))] = {
            "now": int(now), "most": int(most or now), "anon": parts.get("anon", 0), "file": parts.get("file", 0),
            # What it keeps itself: the kernel can take back the files that were read, and their names.
            "own": int(now) - parts.get("file", 0) + parts.get("shmem", 0) - parts.get("slab_reclaimable", 0),
            "names": parts.get("slab_reclaimable", 0), "ended": table(f"{folder}/memory.events").get("oom_kill", 0),
            # What stays in memory whatever happens: pages of the program itself, of one that asked for it.
            "locked": parts.get("unevictable", 0),
            "cpu_us": table(f"{folder}/cpu.stat").get("usage_usec", 0), "stalled": stalled(f"{folder}/memory.pressure"),
            # What the kernel may not take from it, and pages that it has read again.
            "kept": read(f"{folder}/memory.min").strip(), "again": parts.get("workingset_refault_file", 0),
        }
    parts = table(f"{ALL}/memory.stat")
    together = {
        "now": int(read(f"{ALL}/memory.current") or 0), "max": read(f"{ALL}/memory.max").strip(), "high": read(f"{ALL}/memory.high").strip(),
        # What the kernel can take back: files that were read, and their names.
        "cache": parts.get("file", 0) - parts.get("shmem", 0), "names": parts.get("slab_reclaimable", 0),
        "stalled": stalled(f"{ALL}/memory.pressure") or [0, 0],
    }
    return {
        "at": time.time(), "available": memory["MemAvailable"] << 10, "free": memory["MemFree"] << 10,
        # The pages of all files, those of the programs that run among them, and the names of files. The kernel calls both available.
        "files": (memory["Active(file)"] + memory["Inactive(file)"]) << 10, "names": memory["SReclaimable"] << 10,
        "ended": table("/proc/vmstat").get("oom_kill", 0), "stalled": stalled("/proc/pressure/memory"), "all": together, "groups": groups,
        # In hundredths of a second: user, nice, system, idle, waits for the disk, interrupts (two), taken by the host.
        "cpu": [int(n) for n in read("/proc/stat").partition("\n")[0].split()[1:9]],
        "stalled_cpu": stalled("/proc/pressure/cpu"), "stalled_io": stalled("/proc/pressure/io"), "disk": disk(),
    }


def goes_on():
    """Also on a server without memory, which reads its programs from the disk again and again and does nothing else: what this
    one uses stays in memory. Nobody else sees that."""
    current, future, on_fault = 1, 2, 4
    if ctypes.CDLL(None, use_errno=True).mlockall(current | future | on_fault):
        print(f"cannot stay in memory: {os.strerror(ctypes.get_errno())}", file=sys.stderr, flush=True)
    os.nice(-15)


def main():
    goes_on()
    with open(sys.argv[1], "a", buffering=1) as out:
        while True:
            out.write(json.dumps(sample()) + "\n")
            time.sleep(0.25)


if __name__ == "__main__":
    main()
