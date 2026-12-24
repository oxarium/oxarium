#!/usr/bin/env python3
"""A measurement, never for main: where each of our processes' memory is (KiB of PSS), and its huge pages."""
import os, re


def read(p):
    try:
        with open(p, "rb") as f:
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


print("kernel", os.uname().release)
base = "/sys/kernel/mm/transparent_hugepage/"
print("thp:", "enabled", read(base + "enabled").strip(), "| defrag", read(base + "defrag").strip(), "| shmem", read(base + "shmem_enabled").strip(),
      "| khugepaged", {k: read(base + "khugepaged/" + k).strip() for k in ("max_ptes_none", "pages_to_scan", "scan_sleep_millisecs", "pages_collapsed", "full_scans")})
print("sizes:", " ".join(f"{n[10:]}={(re.search(r'\[(\w+)\]', read(base + n + '/enabled')) or [0, '?'])[1]}" for n in sorted(os.listdir(base)) if n.startswith("hugepages-")),
      "| 64kB faults", read(base + "hugepages-64kB/stats/anon_fault_alloc").strip())
print("vmstat:", " ".join(l for l in read("/proc/vmstat").splitlines() if l.startswith(("thp_fault", "thp_collapse", "thp_file"))))
print("buddy:", read("/proc/buddyinfo").replace("\n", " | "))
for pid in sorted((p for p in os.listdir("/proc") if p.isdigit()), key=int):
    exe = ""
    try:
        exe = os.readlink(f"/proc/{pid}/exe")
    except OSError:
        continue
    if not re.search(r"oxarium|postgres|containerd", exe):
        continue
    roll = dict(re.findall(r"^(\w+):\s+(\d+) kB", read(f"/proc/{pid}/smaps_rollup"), re.M))
    title = read(f"/proc/{pid}/cmdline").replace("\0", " ")[:70]
    thp = re.search(r"THP_enabled:\s+(\d)", read(f"/proc/{pid}/status"))
    print(f"\n{pid} {title} | THP_enabled {thp and thp.group(1)} | "
          + " ".join(f"{k} {roll.get(k)}" for k in ("Rss", "Pss", "Pss_Anon", "Pss_File", "Pss_Shmem", "Private_Dirty", "AnonHugePages", "FilePmdMapped")))
    if "postgres" in exe:
        continue
    maps = []
    for block in re.split(r"(?m)^(?=[0-9a-f]+-[0-9a-f]+ )", read(f"/proc/{pid}/smaps")):
        if not block.strip():
            continue
        head = block.splitlines()[0].split(None, 5)
        v = {k: int(n) for k, n in re.findall(r"^(\w+):\s+(\d+) kB", block, re.M)}
        maps.append((v.get("Pss", 0), v.get("Size", 0), v.get("AnonHugePages", 0), v.get("Private_Dirty", 0), head[1], head[5] if len(head) > 5 else "(anon)"))
    for m in sorted(maps, reverse=True)[:9]:
        print("   pss %6d  size %8d  huge %6d  dirty %6d  %s %s" % m)
