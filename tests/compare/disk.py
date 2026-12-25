#!/usr/bin/env python3
"""Inserts on a server whose disk is slow: what they wait for, and what the archive of the write-ahead log has to do with it.

One machine with Oxarium on it, as install.sh leaves it. QEMU holds its disk down to so many writes and so many bytes a
second, as a small volume of a cloud is; the journal of the file system counts, too. The database, its write-ahead log,
the server's own storage and everything else of the platform are on that one disk.

  disk.py run STATE.json OUT.jsonl
  disk.py report OUT.jsonl [WAL-G]    the result as Markdown; with the archive's program, what that computes

The states, each measured in every round, one after the other:
  archive     as installed: every full segment of the log (4 MiB) is compressed, encrypted and sent to the server's own
              storage, which answers once it is on the disk
  off         the archive command is /bin/true, as on a server without a storage
  elsewhere   the storage's files are on a second disk that nobody holds down
  zeroed      as installed, with wal_init_zero = on (a new segment is written once before it is used)
  off-zeroed  `off` with wal_init_zero = on
  new         as installed, but every segment of the log is a new one (wal_recycle = off), as in the first minutes of a
              load that comes after a quiet time. In the states above the log has grown to the load's size before, and
              its segments are used again
  new-zeroed  `new` with wal_init_zero = on

The calls are the comparison's (speed.py): one row, and 100 rows in one request, with 10 and with 60 clients, each in a
loop with one request at a time. Before each measurement the archive catches up, the table is emptied and the database
writes a checkpoint, all of it with the disk set free.

Counted while it runs: the answers and their times; what the database waited for its log (pg_stat_io); what the disk
was given, by who wrote it; and for the archive the time and the processor time of each segment's command, the
reading of the segment, the storage's writing and its waiting for the disk (bpftrace).

env: as speed.py, and DISK, `<writes a second>/<million bytes a second>` or `free`; ROUNDS (3), SECONDS_EACH (15), STATES.
"""
import bisect
import importlib.util
import json
import os
import re
import socket
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("speed", os.path.join(HERE, "speed.py"))
speed = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(speed)

ROUNDS = int(os.environ.get("ROUNDS") or 3)
SECONDS = int(os.environ.get("SECONDS_EACH") or 15)
KNOWN = "archive off elsewhere zeroed off-zeroed new new-zeroed".split()
STATES = (os.environ.get("STATES") or " ".join(KNOWN)).split()
CALLS = ["insert", "insert100"]
CLIENTS = [10, 60]
DISK = os.environ.get("DISK") or "free"
WRITES, MEGABYTES = (0, 0) if DISK == "free" else map(int, DISK.split("/"))

# The database that is measured, as speed.py finds it, and its superuser over its own socket.
FIND = r'''set -eu
pg=""
for d in /var/lib/oxarium-node/volumes/*/pg; do
  [ "$(psql -XqAt -h "$d/run" -U postgres -d main -c "SELECT 1 FROM pg_class WHERE relname = 'comments' AND relkind = 'r'" 2>&1)" != 1 ] || pg=$d
done
[ -n "$pg" ] || { echo "no database has the table" >&2; exit 1; }
ask() { psql -XqAt -v ON_ERROR_STOP=1 -h "$pg/run" -U postgres -d main -c "$1"; }
waiting() { find "$pg/data/pg_wal/archive_status" -name '*.ready' | wc -l; }
'''

# The settings of a state, in the file that Postgres reads after the agent's.
SETTINGS = FIND + r'''
printf '%s\n' "track_wal_io_timing = on" "$@" > "$pg/data/postgresql.auto.conf"
ask "SELECT pg_reload_conf()" >/dev/null
sleep 1
ask "SELECT name || ' = ' || current_setting(name) FROM pg_settings WHERE name IN ('archive_command', 'wal_init_zero', 'wal_recycle', 'track_wal_io_timing') ORDER BY name" |
  sed 's/ = .*wal-g.*/ = wal-g/' | tr '\n' ' '
'''

CAUGHT_UP = FIND + r'''
for _ in $(seq 1 500); do
  [ "$(waiting)" != 0 ] || { echo caught up; exit 0; }
  sleep 0.5
done
echo "the archive does not catch up: $(waiting) segments wait" >&2
exit 1
'''

# The storage's folder on the first disk or on the second. Its archive waits meanwhile: nothing is sent.
MOVE = r'''set -eu
systemctl stop oxarium-storage.socket oxarium-storage.service
if [ "$1" = elsewhere ]; then
  [ -d /mnt/second/storage ] || cp -a /var/lib/oxarium/storage /mnt/second/storage
  mount --bind /mnt/second/storage /var/lib/oxarium/storage
elif mountpoint -q /var/lib/oxarium/storage; then
  umount /var/lib/oxarium/storage
fi
systemctl start oxarium-storage.socket
findmnt -no SOURCE -T /var/lib/oxarium/storage
'''

# No segment of the log is left that was made before it is needed.
USED_UP = FIND + r'''
for _ in $(seq 1 20); do
  left=$(ask "SELECT count(*) FROM pg_ls_waldir() WHERE name ~ '^[0-9A-F]{24}$' AND name > pg_walfile_name(pg_current_wal_lsn())")
  [ "$left" != 0 ] || { echo used up; exit 0; }
  ask "DO \$\$ BEGIN FOR i IN 1..$left LOOP PERFORM pg_logical_emit_message(false, 'next', ''); PERFORM pg_switch_wal(); END LOOP; END \$\$"
done
echo "$left segments of the log are left" >&2
exit 1
'''

TRACE = r'''
BEGIN { printf("ready\n"); }
kprobe:ext4_sync_file { @s[tid] = nsecs; }
kretprobe:ext4_sync_file /@s[tid]/ {
  @sync_ns[comm, cgroup] = sum(nsecs - @s[tid]); @syncs[comm, cgroup] = count(); delete(@s[tid]);
}
kprobe:ext4_file_write_iter { @w[tid] = nsecs; }
kretprobe:ext4_file_write_iter /@w[tid]/ {
  @write_ns[comm, cgroup] = sum(nsecs - @w[tid]); @writes[comm, cgroup] = count();
  @write_bytes[comm, cgroup] = sum((int64)retval > 0 ? retval : 0); delete(@w[tid]);
}
kprobe:ext4_file_read_iter { @r[tid] = nsecs; }
kretprobe:ext4_file_read_iter /@r[tid]/ {
  @read_ns[comm, cgroup] = sum(nsecs - @r[tid]); @read_bytes[comm, cgroup] = sum((int64)retval > 0 ? retval : 0); delete(@r[tid]);
}
tracepoint:block:block_bio_queue /args.dev == FIRST_DISK/ {
  @bios[comm, cgroup, args.rwbs] = count(); @sectors[comm, cgroup, args.rwbs] = sum(args.nr_sector);
}
tracepoint:sched:sched_process_exec /comm == "wal-g"/ { @e[pid] = nsecs; }
profile:hz:997 /comm == "wal-g"/ { @at[reg("ip")] = count(); }
tracepoint:sched:sched_process_exit /comm == "wal-g"/ {
  @command_cpu_ns = sum(((struct task_struct *)curtask)->se.sum_exec_runtime);
}
tracepoint:sched:sched_process_exit /tid == pid && @e[pid]/ {
  @command_ns = sum(nsecs - @e[pid]); @commands = count(); delete(@e[pid]);
}
END { clear(@s); clear(@w); clear(@r); clear(@e); }
'''

TRACE_ON = r'''set -eu
rm -f /run/trace.json
bpftrace -f json -o /run/trace.json /run/trace.bt > /run/trace.err 2>&1 &
echo $! > /run/trace.pid
for _ in $(seq 1 300); do
  ! grep -qs ready /run/trace.json || exit 0
  sleep 0.1
done
cat /run/trace.err >&2
exit 1
'''

TRACE_OFF = r'''set -eu
pid=$(cat /run/trace.pid)
kill -INT "$pid"
for _ in $(seq 1 300); do
  kill -0 "$pid" 2>/dev/null || { cat /run/trace.json; exit 0; }
  sleep 0.1
done
echo "the trace does not end" >&2
exit 1
'''

LOOK = FIND + r'''
echo "disk $(cat /sys/block/vda/stat)"
echo "waiting $(waiting)"
ask "SELECT 'wal ' || json_build_object('writes', sum(writes), 'bytes', sum(write_bytes), 'write_ms', sum(write_time), 'syncs', sum(fsyncs),
  'sync_ms', sum(fsync_time), 'new_segments', sum(writes) FILTER (WHERE context = 'init'))::text FROM pg_stat_io WHERE object = 'wal'"
ask "SELECT 'archiver ' || json_build_object('archived', archived_count, 'failed', failed_count)::text FROM pg_stat_archiver"
'''

# The cgroups by their ids, which is how the trace names them.
GROUPS = r'''cd /sys/fs/cgroup && find . -type d -printf '%i %P\n' '''


def qmp(machine, command, **arguments):
    """One command to QEMU; what it answered."""
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(20)
        s.connect(machine.control)
        lines = s.makefile("rw")
        lines.readline()  # the greeting
        for name, given in (("qmp_capabilities", {}), (command, arguments)):
            lines.write(json.dumps({"execute": name, "arguments": given}) + "\n")
            lines.flush()
            while True:
                said = json.loads(lines.readline())
                if "error" in said:
                    raise RuntimeError(f"{name}: {said['error']}")
                if "return" in said:
                    break
        return said["return"]


def hold(machine, writes, megabytes):
    """The first disk takes at most so many writes, and so many million bytes of them, a second; 0: what it can."""
    qmp(machine, "block_set_io_throttle", device="virtio0", bps=0, bps_rd=0, bps_wr=megabytes * 10**6, iops=0, iops_rd=0, iops_wr=writes)


def root(machine, script, *arguments):
    """Runs a script on the machine as root; what it printed."""
    return machine.run("sudo sh -s -- " + " ".join(f"'{a}'" for a in arguments), script)


def able(machine):
    """What the first disk does: small writes one after the other, each on the disk before the next, and large ones."""
    said = root(machine, r'''cd /var/tmp
small=$(LC_ALL=C dd if=/dev/zero of=probe bs=8k count=400 oflag=dsync 2>&1 | tail -n 1)
large=$(LC_ALL=C dd if=/dev/zero of=probe bs=1M count=100 oflag=direct 2>&1 | tail -n 1)
rm -f probe
echo "$small"; echo "$large"''')
    small, large = (float(re.search(r"copied, ([0-9.e-]+) s", line)[1]) for line in said.splitlines())
    return {"synced_writes_per_s": round(400 / small), "megabytes_per_s": round(100 * 1.048576 / large, 1)}


def enter(machine, state):
    """Into a state from the one that was installed."""
    lines = []
    if state.startswith("off"):
        lines.append("archive_command = '/bin/true'")
    if state.endswith("zeroed"):
        lines.append("wal_init_zero = on")
    if state.startswith("new"):
        lines.append("wal_recycle = off")
    said = root(machine, SETTINGS.replace('"$@"', " ".join(f'"{line}"' for line in lines)))
    if state == "elsewhere":
        said += root(machine, MOVE, "elsewhere").strip()
    if state.startswith("new"):
        said += root(machine, USED_UP).strip()
    print(f"{state}: {said}", flush=True)


def leave(machine, state):
    root(machine, CAUGHT_UP)
    if state == "elsewhere":
        root(machine, MOVE, "back")


def look(machine):
    seen = {}
    for line in root(machine, LOOK).splitlines():
        what, _, rest = line.partition(" ")
        if what == "disk":
            f = list(map(int, rest.split()))
            seen["disk"] = {"writes": f[4], "merged": f[5], "sectors": f[6], "write_ms": f[7], "flushes": f[15], "flush_ms": f[16]}
        else:
            seen[what] = json.loads(rest)
    return seen


def less(after, before):
    """What was added between two looks; what still waits is a state, not a sum."""
    return {what: now if what == "waiting" else {k: (v or 0) - (before[what][k] or 0) for k, v in now.items()} for what, now in after.items()}


def traced(text, groups):
    """The trace's sums, the cgroups by name."""
    sums = {}
    for line in text.splitlines():
        if not line.startswith("{"):
            continue
        said = json.loads(line)
        if said.get("type") != "map":
            continue
        for name, value in said["data"].items():
            name = name.lstrip("@")
            if not isinstance(value, dict):
                sums[name] = value
                continue
            for key, number in value.items():
                if name == "at":
                    sums.setdefault(name, {})[key] = number
                    continue
                comm, group, *rest = (part.strip(' "') for part in key.strip("()[]").rsplit(",", 1 + (name in ("bios", "sectors"))))
                sums.setdefault(name, []).append([comm, groups.get(group, group), *rest, number])
    return sums


def grow(system):
    """Lets the log have as many segments as the load fills between two checkpoints: then none is a new one."""
    root(system.machine, SETTINGS.replace('"$@"', ""))
    url, headers = speed.address(system, "insert100")
    for turn in range(12):
        before = look(system.machine)
        speed.one.wrk(url, headers, 60, 12, say=True, **speed.SENT["insert100"])
        made = less(look(system.machine), before)["wal"]["new_segments"]
        system.sql("TRUNCATE comments")
        system.checkpoint()
        if not made:
            print(f"the log has its size after {turn + 1} times", flush=True)
            return
    raise RuntimeError(f"the log still grows: {made} new segments")


def one_cell(system, call, clients):
    machine = system.machine
    root(machine, CAUGHT_UP)
    system.renew()
    system.sql("TRUNCATE comments")
    system.checkpoint()
    root(machine, "sync")
    url, headers = speed.address(system, call)
    extra = speed.SENT[call]
    machine.name_parts()
    root(machine, TRACE_ON)
    try:
        hold(machine, WRITES, MEGABYTES)
        speed.one.wrk(url, headers, clients, 2, say=True, **extra)  # connections open; the limit's first second is over
        before, busy_before = look(machine), machine.busy()
        began = time.monotonic()
        result = speed.one.wrk(url, headers, clients, SECONDS, say=True, **extra)
        seconds = time.monotonic() - began
        after, busy_after = look(machine), machine.busy()
    finally:
        hold(machine, 0, 0)
        trace = root(machine, TRACE_OFF)
    groups = dict(line.split(" ", 1) for line in machine.run("sudo sh -c '" + GROUPS.replace("'", "'\\''") + "'").splitlines() if " " in line)
    parts = {name: round(used - busy_before[1].get(name, 0), 3) for name, used in busy_after[1].items()}
    return {**result, "looked_s": round(seconds, 2), "cpu_s": round(busy_after[0] - busy_before[0], 2),
            "parts_s": {k: v for k, v in parts.items() if v > 0}, **less(after, before), "trace": traced(trace, groups)}


def run(state_path, out_path):
    if not set(STATES) <= set(KNOWN):
        raise SystemExit(f"no such state: {', '.join(sorted(set(STATES) - set(KNOWN)))}")
    system = speed.Oxarium(json.load(open(state_path)))
    machine = system.machine
    # As the kernel's tracepoint numbers a disk: its major number 20 bits up.
    major, minor = map(int, machine.run("cat /sys/block/vda/dev").strip().split(":"))
    machine.run("sudo tee /run/trace.bt >/dev/null", TRACE.replace("FIRST_DISK", str(major << 20 | minor)))
    with open(out_path, "a", buffering=1) as out:
        free = able(machine)
        hold(machine, WRITES, MEGABYTES)
        held = able(machine)
        hold(machine, 0, 0)
        out.write(json.dumps({"disk": DISK, "free": free, "held": held, "settings": dict(system.sql(speed.SHOW))}) + "\n")
        print(f"the disk {DISK}: free {free}, held {held}", flush=True)
        grown = False
        for turn in range(ROUNDS):
            # Each round begins with another state.
            shift = turn * 2 % len(STATES)
            for state in STATES[shift:] + STATES[:shift]:
                root(machine, CAUGHT_UP)
                if not grown and not state.startswith("new"):
                    system.renew()
                    grow(system)
                grown = not state.startswith("new")
                enter(machine, state)
                try:
                    for call in CALLS:
                        for clients in CLIENTS:
                            result = one_cell(system, call, clients)
                            out.write(json.dumps({"round": turn + 1, "disk": DISK, "state": state, "call": call, "clients": clients, **result}) + "\n")
                            wal = result["wal"]
                            print(f"{time.strftime('%H:%M:%S', time.gmtime())} {turn + 1} {DISK} {state}: {call} {clients}: {result['ok'] / result['seconds']:.0f}/s, p50 {result['p50_ms']} "
                                  f"p95 {result['p95_ms']} ms, refused {result['refused']}, broken {result['broken']}; the log synced {wal['syncs']} times, "
                                  f"{wal['sync_ms'] / max(wal['syncs'], 1):.1f} ms each, {wal['new_segments']} new segments; "
                                  f"{result['archiver']['archived']} segments archived, "
                                  f"{result['waiting']} wait; {result['disk']['writes']} writes, {result['disk']['sectors'] / 2048:.0f} MiB", flush=True)
                finally:
                    leave(machine, state)


def who(comm, group):
    """Whose writes these are."""
    if comm.startswith("jbd2"):
        return "journal"
    if comm.startswith("kworker"):
        return "write-back"
    if comm.startswith("oxarium-storage") or group.endswith("oxarium-storage.service"):
        return "storage"
    if comm == "postgres" and group.startswith("oxarium/"):
        return "database"
    return "others"


def functions(path):
    """The Go functions of a program, by where they begin (its line table, which a stripped one still has)."""
    raw = open(path, "rb").read()
    if raw[:4] != b"\x7fELF" or raw[0x10] != 2:
        raise RuntimeError("not a program with fixed addresses")
    u = lambda at, size: int.from_bytes(raw[at:at + size], "little")
    sections, size, count, names = u(0x28, 8), u(0x3A, 2), u(0x3C, 2), u(0x3E, 2)
    heads = [sections + i * size for i in range(count)]
    strings = u(heads[names] + 0x18, 8)
    named = {}
    for head in heads:
        at = strings + u(head, 4)
        named[raw[at:raw.index(b"\0", at)]] = head
    if b".gopclntab" not in named:
        raise RuntimeError("no Go line table")
    table = u(named[b".gopclntab"] + 0x18, 8)
    if u(table, 4) not in (0xFFFFFFF0, 0xFFFFFFF1):
        raise RuntimeError(f"a Go line table of another kind: {u(table, 4):#x}")
    many, text, names_at, lines_at = u(table + 8, 8), u(table + 24, 8), u(table + 32, 8), u(table + 64, 8)
    # A newer Go leaves the beginning of its code out of the table.
    text = text or u(named[b".text"] + 0x10, 8)
    found = []
    for i in range(many):
        entry, info = u(table + lines_at + i * 8, 4), u(table + lines_at + i * 8 + 4, 4)
        at = table + names_at + u(table + lines_at + info + 4, 4)
        found.append((text + entry, raw[at:raw.index(b"\0", at)].decode()))
    return found, text + u(table + lines_at + many * 8, 4)


def where_it_computes(cells, program):
    """The samples of the archive's command by the package that was running."""
    begin, end = functions(program)
    starts = [at for at, _ in begin]
    packages = {}
    for c in cells:
        for at, number in c["trace"].get("at", {}).items():
            at = int(at, 0) % 2**64
            if at >= 2**63:
                package = "(the kernel)"
            elif not starts[0] <= at < end:
                package = "(C: the encryption, the memory it takes)"
            else:
                folder, slash, name = begin[bisect.bisect_right(starts, at) - 1][1].rpartition("/")
                package = folder + slash + name.split(".", 1)[0] + (" (its start)" if ".init" in name else "")
            packages[package] = packages.get(package, 0) + number
    whole = sum(packages.values())
    if whole:
        print(f"\n### What the command computes ({whole:,} samples)\n\n| | share |\n| --- | --- |")
        for package, number in sorted(packages.items(), key=lambda x: -x[1])[:20]:
            print(f"| {package} | {number / whole:.1%} |")


def report(path):
    lines = [json.loads(line) for line in open(path)]
    head, cells = lines[0], lines[1:]
    states = [s for s in STATES if any(c["state"] == s for c in cells)]
    print(f"## The disk: {head['disk']}\n\nFree it does {head['free']}, held down {head['held']}.\n")

    def of(state, call, clients, take):
        return [take(c) for c in cells if (c["state"], c["call"], c["clients"]) == (state, call, clients)]

    def cell(values, digits=0):
        mean = statistics.mean(values)
        error = statistics.stdev(values) / len(values) ** 0.5 if len(values) > 1 else 0
        return f"{mean:,.{digits}f} ± {error:,.{digits}f}"

    for call in CALLS:
        for clients in CLIENTS:
            print(f"### {call}, {clients} clients\n")
            print("| | answers a second | p50 ms | p95 ms | the log's sync, ms | its syncs a second | disk: writes a second | MiB a second | new segments | archived | still wait |")
            print("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
            for state in states:
                get = lambda take, digits=0: cell(of(state, call, clients, take), digits)
                print(f"| {state} | {get(lambda c: c['ok'] / c['seconds'])} | {get(lambda c: c['p50_ms'], 1)} | {get(lambda c: c['p95_ms'], 1)} "
                      f"| {get(lambda c: c['wal']['sync_ms'] / max(c['wal']['syncs'], 1), 1)} | {get(lambda c: c['wal']['syncs'] / c['looked_s'])} "
                      f"| {get(lambda c: c['disk']['writes'] / c['looked_s'])} | {get(lambda c: c['disk']['sectors'] / 2048 / c['looked_s'], 1)} "
                      f"| {get(lambda c: c['wal']['new_segments'], 1)} | {get(lambda c: c['archiver']['archived'], 1)} | {get(lambda c: c['waiting'], 1)} |")
            print()

    print("### Who gave the disk its writes, a second (writes / MiB)\n")
    names = ["database", "storage", "journal", "write-back", "others"]
    print(f"| | {' | '.join(names)} |\n| --- |{' --- |' * len(names)}")
    for call in CALLS:
        for clients in CLIENTS:
            for state in states:
                row = []
                for name in names:
                    def share(c, what, divide):
                        return sum(n for comm, group, flags, n in c["trace"].get(what, []) if "W" in flags and who(comm, group) == name) / divide / c["looked_s"]
                    row.append(f"{statistics.mean(of(state, call, clients, lambda c: share(c, 'bios', 1))):,.0f} / "
                               f"{statistics.mean(of(state, call, clients, lambda c: share(c, 'sectors', 2048))):,.1f}")
                print(f"| {call} {clients} {state} | {' | '.join(row)} |")

    print("\n### A segment's way into the archive, ms each\n")
    print("| | segments | the command | its processor time | reads the segment | the storage writes | the storage waits for the disk |\n| --- | --- | --- | --- | --- | --- | --- |")
    for call in CALLS:
        for clients in CLIENTS:
            for state in states:
                some = [c for c in cells if (c["state"], c["call"], c["clients"]) == (state, call, clients) and c["trace"].get("commands")]
                count = sum(c["trace"]["commands"] for c in some)
                if not count:
                    continue

                def total(what, name):
                    if name is None:
                        return sum(c["trace"].get(what, 0) for c in some) / count / 1e6
                    return sum(n for c in some for comm, group, n in c["trace"].get(what, []) if (comm if name == "wal-g" else who(comm, group)) == name) / count / 1e6
                print(f"| {call} {clients} {state} | {count} | {total('command_ns', None):,.0f} | {total('command_cpu_ns', None):,.0f} "
                      f"| {total('read_ns', 'wal-g'):,.1f} | {total('write_ns', 'storage'):,.1f} | {total('sync_ns', 'storage'):,.0f} |")

    if len(sys.argv) == 4:
        where_it_computes(cells, sys.argv[3])


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "run":
        run(sys.argv[2], sys.argv[3])
    elif len(sys.argv) in (3, 4) and sys.argv[1] == "report":
        report(sys.argv[2])
    else:
        raise SystemExit(__doc__)
