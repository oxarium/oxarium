#!/usr/bin/env python3
"""Runs on the machine as root, for backups.py, building.py and hungry.py: four times a second what is left of its memory, who has how much,
how long programs had to wait for some, and whom the kernel has ended for it; and, since the start, who had the processors for how
long and what the disk did. One JSON line each. On this branch also who holds the names of files, and what happens to a
server that stands still for twenty seconds when these are given back.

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


def slabs():
    """The kinds of objects that take more than two mebibytes: how many are in use, how many there is room for, the bytes of
    one, and the bytes of all their pages."""
    found = {}
    for line in read("/proc/slabinfo").splitlines()[2:]:
        name, used, room, size, _, pages, _, _, _, _, _, _, _, slabs_, *_ = line.split()
        taken = int(slabs_) * int(pages) * 4096
        if taken > 2 << 20:
            found[name] = [int(used), int(room), int(size), taken]
    return found


def others():
    """All other cgroups of the first two levels that hold something: all, files, names."""
    found = {}
    for folder in glob.glob("/sys/fs/cgroup/*/") + glob.glob("/sys/fs/cgroup/*/*/"):
        now, parts = int(read(f"{folder}memory.current") or 0), table(f"{folder}memory.stat")
        if now > 1 << 20:
            found[folder[len("/sys/fs/cgroup/"):-1]] = [now, parts.get("file", 0) - parts.get("shmem", 0), parts.get("slab_reclaimable", 0)]
    return found


def sample():
    memory = table("/proc/meminfo")
    counted = table("/proc/vmstat")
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
        # How often this limit has held somebody back.
        "held_back": sum(table(f"{ALL}/memory.events.local").get(name, 0) for name in ("high", "max")),
    }
    return {
        "at": time.time(), "available": memory["MemAvailable"] << 10, "free": memory["MemFree"] << 10,
        "ended": table("/proc/vmstat").get("oom_kill", 0), "stalled": stalled("/proc/pressure/memory"), "all": together, "groups": groups,
        # In hundredths of a second: user, nice, system, idle, waits for the disk, interrupts (two), taken by the host.
        "cpu": [int(n) for n in read("/proc/stat").partition("\n")[0].split()[1:9]],
        "stalled_cpu": stalled("/proc/pressure/cpu"), "stalled_io": stalled("/proc/pressure/io"), "disk": disk(),
        # The pages of all files, the names of files, and what the kernel keeps.
        "files": (memory["Active(file)"] + memory["Inactive(file)"]) << 10, "names": memory["SReclaimable"] << 10,
        "kernel": (memory["SUnreclaim"] + memory["PageTables"] + memory["KernelStack"] + memory.get("Percpu", 0)) << 10,
        "mapped": memory["Mapped"] << 10, "locked": memory["Mlocked"] << 10,
        "counted": {name: counted.get(name, 0) for name in (
            "pgsteal_kswapd", "pgsteal_direct", "pgscan_kswapd", "pgscan_direct", "slabs_scanned", "workingset_refault_file", "pgmajfault",
            "pginodesteal", "kswapd_inodesteal", "allocstall_normal", "allocstall_dma32", "allocstall_movable")},
    }


def details():
    try:
        return {"slabs": slabs(), "others": others()}
    except (OSError, ValueError) as error:
        return {"error": f"{error}"}


def goes_on():
    """Also when the server reads its programs from the disk again and again: what this one uses stays in memory."""
    current, future, on_fault = 1, 2, 4
    if ctypes.CDLL(None, use_errno=True).mlockall(current | future | on_fault):
        print(f"cannot stay in memory: {os.strerror(ctypes.get_errno())}", file=sys.stderr, flush=True)
    os.nice(-15)


def main():
    goes_on()
    stands, last, looked = [], None, 0
    with open(sys.argv[1], "a", buffering=1) as out:
        while True:
            now = sample()
            if now["at"] - looked > 2:
                looked = now["at"]
                now |= details()
            # Most of the time somebody waits for memory, and there are hardly any files in it.
            if last:
                waits = (now["stalled"][0] - last["stalled"][0]) / 1e6 / (now["at"] - last["at"])
                stands = [*stands, now["at"]] if waits > 0.6 and now["files"] < 48 << 20 else [] if waits < 0.3 else stands
            last = now
            if stands and stands[-1] - stands[0] > 20:
                stands, began = [], time.time()
                with open("/proc/sys/vm/drop_caches", "w") as f:
                    f.write("2")
                now["given_back_in"] = time.time() - began
                now |= details()
            out.write(json.dumps(now) + "\n")
            time.sleep(0.25)


if __name__ == "__main__":
    main()
