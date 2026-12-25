#!/usr/bin/env python3
"""One look at a whole machine: the memory of every process, the CPU time used since the start and the disk.

Runs inside the measured machine as root and prints one JSON object. Nothing in it knows any product: the
same look is taken at the fresh machine and after an install, and the difference is what the install added.

  memory  PSS (`Pss:` of /proc/<pid>/smaps_rollup), summed over all processes: a page that several
          processes share is split between them, so the numbers add up. Grouped by container (its
          name) or by the systemd unit. Kernel threads have none; page cache that no process maps is not
          counted, because the kernel gives it back when somebody needs it.
  cpu     seconds of CPU time that all processes and the kernel used since the machine started, and those of each
          cgroup. What a unit that has ended used stays in its slice's number.
  disk    what the root file system holds, in KiB
"""
import json
import os
import re
import subprocess
import time


def read(path):
    try:
        with open(path, "rb") as f:
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


def containers():
    """Container id -> (name, image), where Docker is installed."""
    try:
        out = subprocess.run(["docker", "ps", "--no-trunc", "--format", "{{.ID}}\t{{.Names}}\t{{.Image}}"],
                             capture_output=True, text=True, timeout=30, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    return {cid: (name, image) for cid, name, image in (line.split("\t") for line in out.splitlines())}


def group(pid, names):
    path = read(f"/proc/{pid}/cgroup").strip().split("::", 1)[-1]
    found = re.search(r"([0-9a-f]{64})", path)
    if found and found.group(1) in names:
        # A Swarm service's container is `name.1.<task id>`.
        return "container " + re.sub(r"\.\d+\.[0-9a-z]{25}$", "", names[found.group(1)][0])
    if path.startswith("/oxarium/"):  # Oxarium's own containers have no Docker: named by their program
        return "container " + os.path.basename(os.readlink(f"/proc/{pid}/exe"))
    unit = next((part for part in reversed(path.split("/")) if part.endswith((".service", ".scope"))), path or "/")
    return re.sub(r"^session-\d+\.scope$", "ssh session", unit)


def cpu_of_groups(names, root="/sys/fs/cgroup"):
    """Seconds of CPU time of every slice, unit and container that is there now."""
    used = {}
    for path, below, _ in os.walk(root):
        group = path.removeprefix(root) or "/"
        # A service's own groups below it are in its number.
        if group.endswith((".service", ".scope")) or group.count("/") > 3:
            below.clear()
        found = re.search(r"^usage_usec (\d+)", read(path + "/cpu.stat"), re.M)
        if found:
            container = re.search(r"([0-9a-f]{64})", group)
            group = f"container {names[container.group(1)][0]}" if container and container.group(1) in names else group
            used[group] = round(int(found.group(1)) / 1e6, 3)
    return used


def main():
    me, names, memory, count = os.getpid(), containers(), {}, {}
    stat = read("/proc/stat").splitlines()[0].split()[1:]
    for name in os.listdir("/proc"):
        if not name.isdigit() or int(name) == me:
            continue
        found = re.search(r"^Pss:\s+(\d+)", read(f"/proc/{name}/smaps_rollup"), re.M)
        if not found:  # a kernel thread, or gone meanwhile
            continue
        try:
            g = group(name, names)
        except OSError:
            continue
        memory[g] = memory.get(g, 0) + int(found.group(1))
        count[g] = count.get(g, 0) + 1
    info = {k: int(v.split()[0]) for k, _, v in (line.partition(":") for line in read("/proc/meminfo").splitlines())
            if k in ("MemTotal", "MemAvailable")}
    # user, nice, system, irq, softirq, steal; not idle and iowait.
    ticks = [int(stat[i]) for i in (0, 1, 2, 5, 6)]
    disk = os.statvfs("/")
    print(json.dumps({
        "at": round(time.time(), 1),
        "memory_kib": dict(sorted(memory.items(), key=lambda kv: -kv[1])),
        "total_kib": sum(memory.values()),
        "processes": count,
        "images": {n: i for n, i in names.values()},
        "available_kib": info["MemAvailable"],
        "machine_kib": info["MemTotal"],
        "cpu_seconds": sum(ticks) / os.sysconf("SC_CLK_TCK"),
        "cpu_groups": cpu_of_groups(names),
        "disk_kib": (disk.f_blocks - disk.f_bfree) * disk.f_frsize // 1024,
    }))


if __name__ == "__main__":
    main()
