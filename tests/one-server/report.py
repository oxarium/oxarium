#!/usr/bin/env python3
"""Turns the samples into the run's result: a Markdown table for the job summary and a JSON file.

  report.py WORKDIR
reads WORKDIR/pss.jsonl (the sampler), phases.jsonl (the driver), parts.json, images.txt,
install-seconds.txt, machine.txt, and writes
WORKDIR/result.json and WORKDIR/summary.md.

The targets are shown beside the numbers and fail nothing: all platform services together
under 100 MB, the control plane under 10 MB, every other Rust service under 10 MB. A request that failed
does, whichever and whenever it was.
"""
import json
import os
import re
import statistics
import sys
import time

MB = 1_000_000 / 1_048_576  # 1 MB in MiB
PLATFORM = [
    ("backend", "Control plane (`oxarium-backend`: API, console, sign-in, embedded analytics)", 10),
    ("postgres", "Control-plane Postgres (all its processes)", None),
    ("containerd", "containerd (container runtime)", None),
    ("node", "Node agent (`oxarium-node`)", 10),
    ("http_router", "HTTP router", 10),
    ("router", "Postgres router", 10),
]
APART = [
    ("storage", "The backups' storage on this machine (`--own-storage`; it runs only while it is used)"),
    ("user_app", "The user's app (its container)"),
    ("user_database", "Databases (the app's, and the Workspace DB of sign-in)"),
    ("other_container", "Other containers"),
    ("shims", "Runtime shims"),
    ("analytics_full", "Full analytics service"),
    ("system", "The system (systemd, journald, sshd, ...)"),
    ("sampler", "This measurement's sampler"),
]
PHASES = ["quiet", "normal", "load", "after", "dropped"]

# What a run may set that the installer does not choose: the input (its variable in upper case),
# and what the report says of it.
EXPERIMENTS = {
    "statement_cache": "a control-plane connection keeps {} prepared statements",
    "db_connections": "the control plane opens {} database connections at most",
    "pg_shared_buffers_mb": "its Postgres has shared_buffers of {} MB",
    "pg_malloc_kib": "its Postgres gives freed memory of {} KiB or more back at once",
}
FIRST_VISITS = [
    ("wake_app", "The app alone (a page that needs no database)"),
    ("wake_app_and_database", "The app and its database"),
]


# What the machine counts about connections (pss.py --net), by where it comes from. The rows of the table that
# are not zero in every phase; TCPAbort* is each counter of that name.
COUNTERS = {
    "tcp": [
        "RetransSegs", "TCPSynRetrans", "ListenDrops", "ListenOverflows", "TCPTimeWaitOverflow", "TCPACKSkippedTimeWait",
        "TCPChallengeACK", "TCPAbort*", "EstabResets",
    ],
    "conntrack": ["drop", "early_drop", "insert_failed", "invalid", "search_restart"],
    "http_router": ["overloaded"],
}


def load_lines(path):
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def text(path, default=""):
    try:
        return open(path).read().strip()
    except OSError:
        return default


def named(phases):
    """The phases by the names of the report: the second quiet one is `after`, the second normal one `dropped`."""
    out = []
    for p in phases:
        late = any(q["phase"] == "load" for q in phases if q["start"] < p["start"])
        out.append(({"quiet": "after", "normal": "dropped"}.get(p["phase"], p["phase"]) if late else p["phase"], p))
    return out


def clock(t):
    return time.strftime("%H:%M:%S", time.gmtime(t)) + f".{int(t * 1000) % 1000:03d}"


def connections(phases):
    """What the machine counted in each phase, as a table: every counter that moved, and the names of those
    that did not."""
    shown = [(name, p["machine"]) for name, p in phases if (p.get("machine") or {}).get("before") and p["machine"].get("after")]
    if not shown:
        return ["", "What the machine counts about connections was not read."]

    rows, still, unread = [], [], []
    for group, wanted in COUNTERS.items():
        there = {k for _, m in shown for k in m["after"].get(group, {})}
        for want in wanted:
            label = "`{}`" if group == "tcp" else group.replace("_", " ") + " `{}`"
            names = sorted(k for k in there if k == want or want.endswith("*") and k.startswith(want[:-1]))
            if not names:
                unread.append(label.format(want))
            for name in names:
                grown = [m["after"].get(group, {}).get(name, 0) - m["before"].get(group, {}).get(name, 0) for _, m in shown]
                if any(grown):
                    rows.append([label.format(name), *map(str, grown)])
                else:
                    still.append(label.format(name))
    # The rules' counters begin again when the node writes its firewall anew.
    for rule in sorted({r for _, m in shown for r in m["after"].get("firewall", {}) if r != "error"}):
        pairs = [(m["before"].get("firewall", {}).get(rule, 0), m["after"].get("firewall", {}).get(rule, 0)) for _, m in shown]
        grown = [after - before if after >= before else after for before, after in pairs]
        if any(grown):
            rows.append([f"the firewall dropped: {rule}", *map(str, grown)])
    dropped = [sum(sum(card.values()) for card in m["after"]["dropped"].values())
               - sum(sum(card.values()) for card in m["before"]["dropped"].values()) for _, m in shown]
    if any(dropped):
        rows.append(["packets dropped at network cards", *map(str, dropped)])
    ends = [m["after"] for _, m in shown]
    unread += sorted({f"what the {name} says ({e[key]['error']})" for e in ends
                      for key, name in (("firewall", "firewall"), ("http_router", "HTTP router")) if "error" in e.get(key, {})})
    rows.append(["at its end: sockets on 443", *(", ".join(f"{n} {k}" for k, n in sorted(e["edge"].items())) for e in ends)])
    rows.append(["at its end: TCP sockets in use / waiting closed", *(f"{e['sockets'].get('inuse')} / {e['sockets'].get('tw')}" for e in ends)])
    rows.append(["at its end: the firewall's table", *(f"{e['table']['count']} of {e['table']['max']}" for e in ends)])
    return [
        "",
        "What the machine counted about connections in each phase (`nstat`, `/proc/net/stat/nf_conntrack`, the HTTP "
        "router's `/healthz`), all of it in `phases.jsonl`:",
        "",
        f"| Counter | {' | '.join(name for name, _ in shown)} |",
        "| --- |" + " ---: |" * len(shown),
        *(f"| {' | '.join(row)} |" for row in rows),
        "",
        f"Zero in every phase: {', '.join(still) or 'none'}.",
        *([f"**Not read**, so nothing is known of them: {', '.join(unread)}."] if unread else []),
    ]


def wakes(phases, log):
    """The wake phase: the first visits by kind, and how long containerd took to start (the node
    agent's log)."""
    phase = next((p for p in phases if p["phase"] == "wake"), None)
    if phase is None:
        return None
    kinds = {}
    for kind, _ in FIRST_VISITS:
        seen = [v for v in phase["visits"] if v["kind"] == kind]
        if seen:
            seconds = [v["seconds"] for v in seen]
            kinds[kind] = {
                "visits": len(seen),
                "failed": phase["requests"].get(kind, {}).get("failed", 0),
                "median_s": round(statistics.median(seconds), 2),
                "longest_s": round(max(seconds), 2),
                "containerd_stopped": sum(v["containerd_stopped"] for v in seen),
            }
    plain = re.sub(r"\x1b\[[0-9;]*m", "", log)
    starts = [int(ms) for ms in re.findall(r"containerd started\b.*?duration_ms\W+(\d+)", plain)]
    return {
        "asked": phase["asked"],
        "error": phase["error"],
        "kinds": kinds,
        "containerd_starts_ms": {"count": len(starts), "median": statistics.median(starts), "longest": max(starts)}
        if starts
        else None,
    }


def failed_requests(failures, most=50):
    """The requests that failed, one line each."""
    if not failures:
        return []
    said = [
        f"| {f['phase']} | {f['what']} | {clock(f['began'])} | {clock(f['ended'])} | {f['error'].replace('|', chr(92) + '|')} |"
        for f in sorted(failures, key=lambda f: f["began"])
    ]
    return [
        "",
        f"Requests that failed (UTC, the runner's clock){f', the first {most} of {len(said)}' if len(said) > most else ''}. How the "
        "connections stood while one waited longer than 5 s: `stuck/` in the artifact.",
        "",
        "| Phase | Request | Began | Ended | What went wrong |",
        "| --- | --- | --- | --- | --- |",
        *said[:most],
    ]


def started_anew(samples, before, after):
    """Services that fell over and came back while the samples were taken, which need not fail a request.
    Those that run all the time have to be the same process from the first sample to the last. Of every other,
    systemd counts how often it started it again by itself (`systemctl show`, before the phases and after them)."""
    said, last = [], {}
    for sample in samples:
        now = sample.get("always")
        if now is None:   # a sample from before this was looked at
            continue
        for name in sorted(last.keys() | now.keys()):
            pids = sorted(now.get(name, []))
            if name in last and pids != last[name]:
                at = time.strftime("%H:%M:%S", time.gmtime(sample["t"]))
                said.append(f"{name}: another process than before at {at}" if pids else f"{name}: not running at {at}")
            last[name] = pids

    def counted(shown):
        units = (dict(line.split("=", 1) for line in block.splitlines() if "=" in line) for block in shown.split("\n\n"))
        return {u["Id"]: int(u["NRestarts"]) for u in units if u.get("Id") and u.get("NRestarts", "").isdigit()}

    first = counted(before)
    for unit, times in sorted(counted(after).items()):
        if times > first.get(unit, 0):
            said.append(f"{unit}: systemd started it again {times - first.get(unit, 0)} time(s)")
    return said


def origin(repo, part):
    """Where a part comes from: its dry run, or the page of the release that it is taken from."""
    return part.get("run") or f"https://github.com/oxarium/{repo}/releases/tag/v{part['published']}"


def main():
    work = sys.argv[1]
    samples = load_lines(os.path.join(work, "pss.jsonl"))
    phases = load_lines(os.path.join(work, "phases.jsonl"))
    images = dict(line.split(" ", 1) for line in text(os.path.join(work, "images.txt")).splitlines() if " " in line)
    def grouped(sample):
        out = {}
        for g, kib in sample["kib"].items():
            out[g] = out.get(g, 0) + kib / 1024
        return out

    per_phase = {}
    for name, p in named(phases):
        rows = [grouped(s) for s in samples if p["start"] <= s["t"] <= p["end"]]
        if not rows:
            continue
        stats = {}
        for g in {k for r in rows for k in r}:
            values = [r.get(g, 0.0) for r in rows]
            stats[g] = {"mean": sum(values) / len(values), "max": max(values)}
        totals = [sum(r.get(g, 0.0) for g, _, _ in PLATFORM) for r in rows]
        stats["total"] = {"mean": sum(totals) / len(totals), "max": max(totals)}
        inside = [s for s in samples if p["start"] <= s["t"] <= p["end"]]
        machine = [s["mem"] for s in inside]
        # What the PSS is made of: anon (heap, stacks: stays), file (program code and other mapped
        # files: the kernel can drop it and read it again), shmem (Postgres' shared buffers).
        parts = {}
        for s in inside:
            for g, kib in s.get("parts_kib", {}).items():
                acc = parts.setdefault(g, {"anon": 0.0, "file": 0.0, "shmem": 0.0})
                for k in acc:
                    acc[k] += kib.get(k, 0) / 1024 / len(inside)
        pg = [s["processes"].get("postgres", 0) for s in inside]
        # The control-plane Postgres by what its processes do: how many, and their PSS together.
        roles = {}
        for s in inside:
            for process in s.get("postgres", []):
                acc = roles.setdefault(process["role"], {"count": 0.0, "anon": 0.0, "file": 0.0, "shmem": 0.0})
                acc["count"] += 1 / len(inside)
                for k in ("anon", "file", "shmem"):
                    acc[k] += process[k] / 1024 / len(inside)
        per_phase[name] = {
            "samples": len(rows),
            "seconds": round(p["end"] - p["start"]),
            "mib": {g: {k: round(v, 1) for k, v in st.items()} for g, st in stats.items()},
            "parts_mean_mib": {g: {k: round(v, 1) for k, v in acc.items()} for g, acc in parts.items()},
            "postgres_processes": {"mean": round(sum(pg) / len(pg), 1), "max": max(pg)},
            "postgres_roles": {r: {k: round(v, 1) for k, v in acc.items()} for r, acc in roles.items()},
            "requests": p["requests"],
            "mem_available_min_mib": round(min(m.get("MemAvailable", 0) for m in machine) / 1024, 1),
            "oom_kills": max(m.get("oom_kill", 0) for m in machine) - min(m.get("oom_kill", 0) for m in machine),
        }

    result = {
        "machine": text(os.path.join(work, "machine.txt")),
        "install_seconds": int(text(os.path.join(work, "install-seconds.txt"), "0") or 0),
        # curl | sh with the download: the lowest memory available and the most tmpfs held (gate.sh).
        "install_memory": json.loads(text(os.path.join(work, "install-memory.json"), "null") or "null"),
        # The machine's restart before the phases (measure.sh).
        "restart": json.loads(text(os.path.join(work, "restart.json"), "null") or "null"),
        # A backup of the site's database after the restart (measure.sh).
        "backup_after_restart": json.loads(text(os.path.join(work, "backup-after-restart.json"), "null") or "null"),
        "parts": json.loads(text(os.path.join(work, "parts.json"), "{}")),
        "images": images,
        "containerd_idle_stop_seconds": int(text(os.path.join(work, "idle-stop.txt"), "0") or 0),
        "phases": per_phase,
        # Every request that failed, by the runner's clock.
        "failures": [
            {"phase": name, **f, "ended": f["began"] + f["seconds"]} for name, p in named(phases) for f in p.get("failures", [])
        ],
        "wake": wakes(phases, text(os.path.join(work, "wakes.log"))),
        **{key: os.environ.get(key.upper()) or None for key in EXPERIMENTS},
        "exact_code": os.environ.get("DROP_CODE") == "2",
        "postgres_connections": json.loads(text(os.path.join(work, "pg-memory.json"), "[]") or "[]"),
    }
    # A phase in which a request failed is no measurement, and neither is one in which the kernel killed
    # something for memory or a service fell over and came back: the run ends red on any of them (after the
    # report). The targets fail nothing.
    reasons = []
    if "normal" not in per_phase:
        reasons.append("no normal phase was measured")
    for name, p in named(phases):
        failed = sum(r["failed"] for r in p["requests"].values())
        if failed:
            reasons.append(f"{name}: {failed} of {failed + sum(r['ok'] for r in p['requests'].values())} requests failed")
    for name, ph in per_phase.items():
        if ph["oom_kills"]:
            reasons.append(f"{name}: the kernel killed {ph['oom_kills']} process(es) for memory")
    if samples:
        whole = samples[-1]["mem"].get("oom_kill", 0) - samples[0]["mem"].get("oom_kill", 0)
        if whole and not any(ph["oom_kills"] for ph in per_phase.values()):
            reasons.append(f"between phases: the kernel killed {whole} process(es) for memory")
    reasons += started_anew(samples, *(text(os.path.join(work, f"restarts-{when}.txt")) for when in ("before", "after")))
    wake = result["wake"]
    if wake and wake["error"]:
        reasons.append(f"wake: {wake['error']}")
    result["verdict"] = {"measured": not reasons, "reasons": reasons}
    with open(os.path.join(work, "result.json"), "w") as f:
        json.dump(result, f, indent=2)

    shown = [p for p in PHASES if p in per_phase]
    changed = [says.format(result[key]) for key, says in EXPERIMENTS.items() if result[key]]
    head = " | ".join(f"{p} mean | {p} max" for p in shown)
    lines = [
        f"## One server, {os.environ.get('MEMORY_MB') or 1024} MiB, {os.environ.get('CPUS') or 2} vCPU: "
        "memory per service (PSS, MiB)",
        "",
        (
            "**Measured.**"
            if result["verdict"]["measured"]
            else "**Not a measurement:** " + "; ".join(result["verdict"]["reasons"]) + "."
        ),
        *failed_requests(result["failures"]),
        "",
        f"Install (curl | sh, with the download): {result['install_seconds']} s"
        + (
            f", {result['install_memory']['lowest_available_mib']} MiB available at the lowest,"
            f" tmpfs {result['install_memory']['highest_tmpfs_mib']} MiB at the most"
            f" (+{result['install_memory']['tmpfs_growth_mib']})"
            if result["install_memory"]
            else ""
        )
        + ". "
        + (
            f"After a restart of the machine: the console in {result['restart']['console_s']} s, the site and its"
            f" database in {result['restart']['site_s']} s, huge pages `{result['restart']['transparent_hugepage']}`"
            + (
                f", a backup of its database listed {result['backup_after_restart']['seconds']} s after asking"
                if (result["backup_after_restart"] or {}).get("ok")
                else ""
            )
            + ";"
            " every number below is from after it. "
            if result["restart"]
            else ""
        )
        + "containerd idle stop: "
        + (f"after {result['containerd_idle_stop_seconds']} s" if result["containerd_idle_stop_seconds"] else "off")
        + "."
        + (f" **Not the defaults:** {'; '.join(changed)}." if changed else ""),
        "",
        f"| Service | {head} | Target |",
        "| --- |" + " ---: |" * (2 * len(shown)) + " ---: |",
    ]

    def cells(g):
        return " | ".join(
            f"{per_phase[p]['mib'].get(g, {}).get('mean', 0):.1f} | {per_phase[p]['mib'].get(g, {}).get('max', 0):.1f}"
            for p in shown
        )

    for g, label, limit in PLATFORM:
        lines.append(f"| {label} | {cells(g)} | {f'{limit} MB ({limit * MB:.1f} MiB)' if limit else ''} |")
    lines.append(f"| **Platform total** | {cells('total')} | 100 MB ({100 * MB:.1f} MiB) |")
    procs = " | ".join(
        f"{per_phase[p]['postgres_processes']['mean']:.1f} | {per_phase[p]['postgres_processes']['max']}" for p in shown
    )
    lines.append(f"| Control-plane Postgres: processes (count, not MiB) | {procs} | |")
    if "normal" in per_phase:
        lines += [
            "",
            "What the PSS is made of in `normal` (mean MiB): *anon* is heap and stacks, which stay; *file* is "
            "program code and other mapped files, which the kernel can drop and read again; *shmem* is shared "
            "memory (Postgres' shared buffers).",
            "",
            "| Service | anon | file | shmem |",
            "| --- | ---: | ---: | ---: |",
        ]
        made = per_phase["normal"]["parts_mean_mib"]
        for g, label in [(g, label) for g, label, _ in PLATFORM] + APART:
            if g in made:
                m = made[g]
                lines.append(f"| {label} | {m['anon']:.1f} | {m['file']:.1f} | {m['shmem']:.1f} |")
        if "dropped" in per_phase:
            again = per_phase["dropped"]["parts_mean_mib"]
            lines += [
                "",
                "`dropped` is `normal` once more, after the program code of the five single-process services was "
                "dropped from memory. What came back is what this traffic needs (*file*, mean MiB)"
                + (", counted by the page that ran, not with the 64 KiB around it:" if result["exact_code"] else ":"),
                "",
                "| Service | file in `normal` | file in `dropped` |",
                "| --- | ---: | ---: |",
            ]
            for g, label, _ in PLATFORM:
                if g in made and g in again:
                    lines.append(f"| {label} | {made[g]['file']:.1f} | {again[g]['file']:.1f} |")
        roles = per_phase["normal"]["postgres_roles"]
        if roles:
            lines += [
                "",
                "The control-plane Postgres in `normal`, by what its processes do (mean MiB of all of a kind):",
                "",
                "| Process | how many | anon | file | shmem |",
                "| --- | ---: | ---: | ---: | ---: |",
            ]
            for role, r in sorted(roles.items(), key=lambda item: -item[1]["anon"]):
                lines.append(f"| {role} | {r['count']:.1f} | {r['anon']:.1f} | {r['file']:.1f} | {r['shmem']:.1f} |")
    held = result["postgres_connections"]
    if held:
        kinds = sorted({k for c in held for k in c["kinds_kib"]}, key=lambda k: -sum(c["kinds_kib"].get(k, 0) for c in held))
        lines += [
            "",
            "What each connection of the control-plane Postgres holds after the phases (KiB). *anon* is what the "
            "kernel counts; the kinds are Postgres' own account of its heap (`pg_memory.py` says what it leaves out):",
            "",
            "| Connection | age (s) | anon | statements named | " + " | ".join(kinds) + " |",
            "| --- | ---: | ---: | ---: |" + " ---: |" * len(kinds),
        ]
        for c in held:
            lines.append(
                f"| {c['role']}{' (listens)' if c['listens'] else ''} | {c['age_s']} | {c['anon_kib']} | {c['statements']} | "
                + " | ".join(str(c["kinds_kib"].get(k, 0)) for k in kinds) + " |"
            )
    lines += ["", "Listed apart, not in the total:", "", f"| | {head} |", "| --- |" + " ---: |" * (2 * len(shown))]
    for g, label in APART:
        if any(g in per_phase[p]["mib"] for p in shown):
            lines.append(f"| {label} | {cells(g)} |")
    lines += ["", "| Phase | seconds | requests (ok / failed, p50 / p95 ms) | lowest MemAvailable (MiB) | OOM kills |", "| --- | ---: | --- | ---: | ---: |"]
    for p in shown:
        ph = per_phase[p]
        reqs = "; ".join(
            f"{k}: {v['ok']} / {v['failed']}, {v['p50_ms']:.0f} / {v['p95_ms']:.0f}" for k, v in sorted(ph["requests"].items())
        ) or "none"
        lines.append(f"| {p} | {ph['seconds']} | {reqs} | {ph['mem_available_min_mib']} | {ph['oom_kills']} |")
    if wake:
        lines += [
            "",
            "First visits when the app and its database are asleep (seconds, over HTTPS from the runner):",
            "",
            "| What has to wake | visits (failed) | median | longest | containerd was stopped |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
        for kind, label in FIRST_VISITS:
            if kind in wake["kinds"]:
                k = wake["kinds"][kind]
                lines.append(
                    f"| {label} | {k['visits']} ({k['failed']}) | {k['median_s']:.2f} | {k['longest_s']:.2f} "
                    f"| {k['containerd_stopped']} of {k['visits']} |"
                )
        if wake["containerd_starts_ms"]:
            s = wake["containerd_starts_ms"]
            lines += [
                "",
                f"containerd was started {s['count']} times by the node agent: median {s['median']:.0f} ms, "
                f"longest {s['longest']} ms until it answered.",
            ]
    lines += connections(named(phases))
    lines += [
        "",
        "Parts (release dry runs on `main` unless a branch is named, or the release that a part keeps): "
        + ", ".join(
            f"[{r} {v['commit'][:7]}]({origin(r, v)})"
            + ("" if v.get("branch", "main") == "main" else f" (`{v['branch']}`)")
            for r, v in result["parts"].items()
            if "commit" in v
        ),
        "",
        "Images built in this run from those parts and pulled by the machine from the run's own registry: "
        + ", ".join(f"`{k}` `{v.split('@')[-1]}`" for k, v in images.items()),
        "",
        "**Not covered:** a real server pulls these three images from GHCR without a login; that can only be "
        "tried once the packages are public. **One setting differs from an install by hand:** mail is written to "
        "files on the machine (`MAIL_DIR`) instead of sent, for the sign-in codes.",
    ]
    with open(os.path.join(work, "summary.md"), "w") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
