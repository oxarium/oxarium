#!/usr/bin/env python3
"""Puts the results of tests/compare/measure.sh side by side, as Markdown.

  report.py RESULT.json...
"""
import json
import statistics
import sys

NAMES = {"oxarium": "Oxarium", "coolify": "Coolify", "dokploy": "Dokploy", "caprover": "CapRover",
         "supabase": "Supabase (self-hosted)"}


def added(result):
    fresh, first, last, again = (result[k] for k in ("fresh", "first", "last", "again"))
    window = last["at"] - first["at"]
    look = again["cpu_seconds"] - last["cpu_seconds"]
    return {
        "memory": (statistics.mean((first["total_kib"], last["total_kib"])) - fresh["total_kib"]) / 1024,
        "available": (fresh["available_kib"] - last["available_kib"]) / 1024,
        "cpu": 100 * max(0.0, last["cpu_seconds"] - first["cpu_seconds"] - look) / window,
        "disk": (last["disk_kib"] - fresh["disk_kib"]) / 1024,
        "processes": sum(last["processes"].values()) - sum(fresh["processes"].values()),
        "containers": sum(1 for g in last["memory_kib"] if g.startswith("container ")),
        "install": result["install_seconds"],
    }


def middle(rows, key, form):
    values = [r[key] for r in rows]
    low, high = min(values), max(values)
    text = form(statistics.median(values))
    return text if form(low) == form(high) else f"{text} ({form(low)}–{form(high)})"


def main(paths):
    results = {}
    for path in paths:
        with open(path) as f:
            r = json.load(f)
        results.setdefault(r["platform"], []).append(r)
    order = [p for p in NAMES if p in results]
    whole = "{:,.0f}".format
    print("What an install adds to a fresh machine, before anybody uses it. Median of the runs (lowest–highest).\n")
    print("| | Memory, MiB | CPU at rest, % of one core | Disk, MiB | Processes | Containers | Runs |")
    print("| --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for p in order:
        rows = [added(r) for r in results[p]]
        print(f"| {NAMES[p]} | {middle(rows, 'memory', whole)} | {middle(rows, 'cpu', '{:.1f}'.format)} | "
              f"{middle(rows, 'disk', whole)} | {middle(rows, 'processes', whole)} | "
              f"{middle(rows, 'containers', whole)} | {len(rows)} |")
    for p in order:
        r = results[p][0]
        print(f"\n<details><summary>{NAMES[p]}: where the memory is (first run)</summary>\n")
        print("| Process group | MiB | Image |\n| --- | ---: | --- |")
        before = r["fresh"]["memory_kib"]
        for g, kib in r["last"]["memory_kib"].items():
            more = (kib - before.get(g, 0)) / 1024
            if more >= 1:
                name = g.removeprefix("container ")
                image = next((i for n, i in r["last"]["images"].items() if n == name or n.startswith(name + ".")), "")
                print(f"| `{g}` | {more:.1f} | {f'`{image}`' if image else ''} |")
        a = added(r)
        print(f"\nMachine: {r['fresh']['machine_kib'] / 1024:,.0f} MiB. Memory the kernel calls available fell by "
              f"{a['available']:,.0f} MiB. The console answered {a['install']} s after the installer started.\n\n</details>")


if __name__ == "__main__":
    main(sys.argv[1:])
