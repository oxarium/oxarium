#!/usr/bin/env python3
"""What writing to a database costs with the WAL archive: segments of 1, 4 or 16 MiB, WAL-G's upload
concurrency, the overwrite guard, and no archive at all. Each variant is a database of its own on the one
machine (its own project), made with a test build of the node agent that reads /etc/oxarium/bench-wal
(node branch bench/wal-segments). The variants take turns, round after round.

  wal.py run STATE.json PLAN.json OUT.jsonl      the write workloads
  wal.py idle STATE.json PLAN.json OUT.jsonl     what a bigger segment costs when little happens
  wal.py report PLAN.json OUT.jsonl              the result as Markdown

PLAN.json (every key but `variants` has a default):
  {"rounds": 3, "seconds": 75, "clients": [10, 60, 600], "scale": 50, "drain_seconds": 180,
   "workloads": ["tpcb", "insert", "select"], "idle_minutes": 15,
   "variants": [{"name": "1 MiB", "segment": 1},
                {"name": "16 MiB, 4 uploads", "segment": 16, "concurrency": 4},
                {"name": "16 MiB, no guard", "segment": 16, "guard": false},
                {"name": "no archive", "segment": 1, "archive": false}]}

The workloads, through the Postgres router as the app's own login (pgbench on the machine):
  tpcb    pgbench's TPC-B (scale 50: 50 branches, so that 60 clients do not all wait for one row)
  insert  one single-row insert a transaction, what apps do most
  select  pgbench's select: reads must not get slower
For every phase: transactions a second, p50/p95/p99, CPU of Postgres and of the archive (WAL-G, counted
in the archiver's children) apart, MiB of WAL a second, the segments waiting (`.ready`) at the end and the
most during it, how long until none waits, the bucket's requests (Garage's counters), and checkpoints.

env: as speed.py (SSH_KEY, ADMIN_EMAIL, ADMIN_PASSWORD_FILE, CA, DOMAIN, CONSOLE).
Nothing secret is printed: the logins go into a 0600 pgpass on the machine.
"""
import importlib.util
import json
import os
import re
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


drive = _load("drive")
speed = _load("speed")
machine = speed.machine

DEFAULTS = {"rounds": 3, "seconds": 75, "clients": [10, 60, 600], "scale": 50, "drain_seconds": 180,
            "workloads": ["tpcb", "insert", "select"], "idle_minutes": 15}
# TPC-B at 60 clients at most (one pgbench thread a client, see pgbench()).
CLIENTS = {"select": [10], "tpcb": [10, 60]}
PGBIN = "$(ls -d /usr/lib/postgresql/*/bin | tail -n 1)"
PGBENCH = f"PGPASSFILE=/root/one-server/wal-pgpass {PGBIN}/pgbench"
PSQL = f"PGPASSFILE=/root/one-server/wal-pgpass {PGBIN}/psql -XqAt"
INSERT = "INSERT INTO wal_bench (body) VALUES (repeat(md5(random()::text), 4));\n"


def plan(path):
    p = {**DEFAULTS, **json.load(open(path))}
    names = [v["name"] for v in p["variants"]]
    if len(set(names)) != len(names) or not names:
        raise SystemExit("every variant needs a name of its own")
    for v in p["variants"]:
        if v.get("segment", 1) not in (1, 2, 4, 8, 16, 32, 64):
            raise SystemExit(f"{v['name']}: segment is a power of two up to 64")
    return p


def line_for(db_id, v):
    """The variant's line in the agent's bench file."""
    return (f"{db_id} {v.get('segment', 1)} {v.get('concurrency', 1)} "
            f"{'on' if v.get('archive', True) else 'off'} {'on' if v.get('guard', True) else 'off'}")


class Bucket:
    """Garage's request counters on the machine (its admin API on loopback)."""

    def __init__(self):
        self.ok = machine("""set -u
for f in /etc/oxarium-garage/*.toml; do sed -n 's/^admin_token *= *"\\(.*\\)"/\\1/p' "$f"; done | head -n 1 > /root/one-server/garage-admin
t=$(cat /root/one-server/garage-admin)
if [ -z "$t" ]; then f=$(sed -n 's/^admin_token_file *= *"\\(.*\\)"/\\1/p' /etc/oxarium-garage/*.toml | head -n 1); [ -n "$f" ] && cat "$f" > /root/one-server/garage-admin; fi
chmod 0600 /root/one-server/garage-admin
curl -fsS -H "Authorization: Bearer $(cat /root/one-server/garage-admin)" http://127.0.0.1:3903/metrics | grep -c '^api_s3_request_counter' || true
""", check=False).stdout.strip() not in ("", "0")

    def counts(self):
        if not self.ok:
            return {}
        text = machine('curl -fsS -H "Authorization: Bearer $(cat /root/one-server/garage-admin)" '
                       "http://127.0.0.1:3903/metrics", check=False).stdout
        out = {}
        for m in re.finditer(r'^api_s3_request_counter\{([^}]*)\} ([0-9.e+]+)$', text, re.M):
            name = re.search(r'api_endpoint="([^"]+)"', m[1])
            key = name[1] if name else "other"
            out[key] = out.get(key, 0) + float(m[2])
        return out


class Database:
    """One variant's database: its project, logins, cgroup and data directory on the machine."""

    def __init__(self, owner, workspace, v, scale, tag=""):
        self.v = v
        # The size of the next new cluster, before the agent first sees it.
        machine(f"install -d /etc/oxarium; echo '* {v.get('segment', 1)}' >> /etc/oxarium/bench-wal")
        slug = re.sub(r"[^a-z0-9]+", "-", v["name"].lower()).strip("-")
        project = owner.call("POST", f"/v1/workspaces/{workspace}/projects", {"name": f"wal {tag}{slug}"[:40]})
        envs = owner.call("GET", f"/v1/projects/{project['id']}/environments")["data"]
        env = next(e for e in envs if e["kind"] == "production")
        owner.call("POST", f"/v1/environments/{env['id']}/database")
        db = drive.wait(f"{v['name']}: database", lambda: (lambda d: d if d["status"] == "ready" else None)(
            owner.call("GET", f"/v1/environments/{env['id']}/database")), seconds=600)
        self.id = db["id"]
        logins = {role: owner.call("POST", f"/v1/databases/{self.id}/connection/reveal", {"role": role})
                  for role in ("app", "migration")}
        self.user, self.owner_login = logins["app"]["user"], logins["migration"]["user"]
        self.host = router_host()
        entries = "".join(f"{self.host}:5432:main:{one['user']}:{one['password']}\n" for one in logins.values())
        machine(f"umask 077; cat >> /root/one-server/wal-pgpass <<'PASS'\n{entries}PASS\n")
        said = self.sql("SHOW wal_segment_size")
        if said.strip() != f"{v.get('segment', 1)}MB":
            raise RuntimeError(f"{v['name']}: the cluster has segments of {said}, not {v.get('segment', 1)}MB")
        self.find_on_machine()
        # While pgbench fills it: no archive (the bench's numbers start after); then the variant's own line.
        self.bench_line(dict(v, archive=False))
        self.wait_archive_command(False)
        machine(f"{PGBENCH} -h {self.host} -U {self.owner_login} -i -q -s {int(scale)} main 2>&1 | tail -n 2",
                timeout=3600)
        self.sql("CREATE TABLE IF NOT EXISTS wal_bench (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, "
                 "at timestamptz NOT NULL DEFAULT now(), body text NOT NULL)", login=self.owner_login)
        self.sql(f"GRANT INSERT, SELECT ON wal_bench TO {self.user}", login=self.owner_login, check=False)
        self.sql(f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {self.user}", login=self.owner_login, check=False)
        self.sql(f"GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO {self.user}", login=self.owner_login, check=False)
        self.bench_line(v)
        self.wait_archive_command(v.get("archive", True))
        print(f"{v['name']}: database {self.id[:8]}, segments {said}, cgroup {self.cgroup}", flush=True)

    def bench_line(self, v):
        line = line_for(self.id, v)
        machine(f"sed -i '/^{self.id} /d' /etc/oxarium/bench-wal; echo '{line}' >> /etc/oxarium/bench-wal")

    def sql(self, query, login=None, check=True):
        done = machine(f"{PSQL} -h {self.host} -U {login or self.user} main <<'SQL'\n{query};\nSQL\n", check=check)
        return done.stdout.strip()

    def find_on_machine(self):
        """The database's cgroup, its postmaster and data directory, by the address the router reaches."""
        address = self.sql("SELECT host(inet_server_addr())")
        found = machine(f"""for d in /sys/fs/cgroup/oxarium/*/; do
  pid=$(head -n 1 "$d/cgroup.procs"); [ -n "$pid" ] || continue
  [ "$(cat /proc/$pid/comm)" = postgres ] || continue
  nsenter -t "$pid" -n ip -o -4 addr 2>/dev/null | grep -q " {address}/" || continue
  echo "$d $pid /var/lib/postgresql/data"
done""").stdout.split()
        if len(found) != 3:
            raise RuntimeError(f"{self.v['name']}: no cgroup with the address {address}: {found}")
        self.cgroup, self.postmaster, self.data = found

    def wait_archive_command(self, archive):
        """Until the agent has written the variant's archive_command and Postgres has read it."""
        want = "/bin/true" if not archive else "wal-push"
        conf = f"/proc/{self.postmaster}/root/var/lib/postgresql/conf/postgresql.conf"
        drive.wait(f"{self.v['name']}: archive_command in the file", lambda: want in machine(
            f"grep '^archive_command' {conf}", check=False).stdout, seconds=120, every=2)
        # The agent reloads right after writing; the setting as Postgres holds it, where a login may see it.
        said = self.sql("SELECT setting FROM pg_settings WHERE name = 'archive_command'", check=False)
        if said and "insufficient" not in said and want not in said:
            drive.wait(f"{self.v['name']}: archive_command read", lambda: want in self.sql(
                "SELECT setting FROM pg_settings WHERE name = 'archive_command'", check=False), seconds=60, every=2)
        time.sleep(3)


def router_host():
    heard = machine("ss -ltnpH | grep oxarium-router | awk '{print $4}' | grep ':5432$'").stdout.split()
    if len(heard) != 1:
        raise RuntimeError(f"the Postgres router listens on {heard}")
    return heard[0].rsplit(":", 1)[0]


SAMPLER = r"""set -u
cg=$1 pid=$2 data=$3 out=$4
arch() {  # the archiver's own CPU and that of its children (WAL-G), clock ticks
  for p in $(cat "$cg/cgroup.procs"); do
    case "$(tr '\0' ' ' < /proc/$p/cmdline 2>/dev/null)" in *archiver*)
      awk '{print $14 + $15 + $16 + $17}' /proc/$p/stat; return;; esac
  done; echo 0
}
while :; do
  ready=$(ls "/proc/$pid/root$data/pg_wal/archive_status" 2>/dev/null | grep -c '\.ready$')
  usage=$(sed -n 's/^usage_usec //p' "$cg/cpu.stat")
  wbytes=$(awk '{for (i = 2; i <= NF; i++) if ($i ~ /^wbytes=/) {sub("wbytes=", "", $i); s += $i}} END {print s + 0}' "$cg/io.stat")
  echo "$(date +%s.%N | cut -c1-14) $ready $usage $(arch) $wbytes" >> "$out"
  sleep 1
done
"""


def start_sampler(db):
    machine(f"cat > /root/one-server/wal-sampler.sh <<'SH'\n{SAMPLER}SH\nrm -f /run/wal-sample.txt\n"
            f"systemd-run --quiet --unit wal-sampler sh /root/one-server/wal-sampler.sh {db.cgroup} {db.postmaster} {db.data} /run/wal-sample.txt")


def stop_sampler():
    machine("systemctl stop wal-sampler 2>/dev/null; systemctl reset-failed wal-sampler 2>/dev/null; true", check=False)
    rows = [x.split() for x in machine("cat /run/wal-sample.txt 2>/dev/null", check=False).stdout.splitlines()]
    return [(float(r[0]), int(r[1]), int(r[2]), int(r[3]), int(r[4])) for r in rows if len(r) == 5]


def wal_lsn(db):
    return int(db.sql("SELECT pg_wal_lsn_diff(pg_current_wal_lsn(), '0/0')::bigint") or 0)


def checkpoints(db):
    said = db.sql("SELECT num_timed + num_requested FROM pg_stat_checkpointer", check=False)
    if not said.isdigit():
        said = db.sql("SELECT checkpoints_timed + checkpoints_req FROM pg_stat_bgwriter", check=False)
    return int(said) if said.isdigit() else None


def archived(db):
    said = db.sql("SELECT archived_count || ' ' || failed_count FROM pg_stat_archiver", check=False).split()
    return (int(said[0]), int(said[1])) if len(said) == 2 else (0, 0)


def pgbench(db, workload, clients, seconds):
    script = ""
    if workload == "insert":
        machine(f"printf '%s' '{INSERT}' > /root/one-server/wal-insert.sql")
        script = "-f /root/one-server/wal-insert.sql"
    elif workload == "select":
        script = "-S"
    else:
        script = "-b tpcb-like"
    # A script of several statements with -M prepared blocks pgbench's thread while it prepares: with
    # fewer threads than clients, a thread waits for a pool slot that another of its own clients holds
    # inside a transaction, and nothing moves. One thread a client for TPC-B; 60 clients at most there,
    # since 600 threads on two CPUs would measure pgbench itself.
    jobs = clients if workload == "tpcb" else 2
    done = machine(f"""rm -rf /run/wal-pgbench; mkdir -p /run/wal-pgbench; ulimit -n 8192
{PGBENCH} -h {db.host} -U {db.user} -n {script} -M prepared -c {clients} -j {jobs} -T {seconds} \\
  --log --sampling-rate=0.25 --log-prefix=/run/wal-pgbench/t main 2>&1
echo "exit $?"
cat /run/wal-pgbench/t.* 2>/dev/null | awk '{{print "T", $3}}'
rm -rf /run/wal-pgbench""", check=False, timeout=seconds + 300)
    text = done.stdout
    took = sorted(int(x.split()[1]) for x in text.splitlines() if x.startswith("T "))
    count = re.search(r"transactions actually processed: (\d+)", text)
    rate = re.search(r"^tps = ([0-9.]+)", text, re.M)
    failed = re.search(r"number of failed transactions: (\d+)", text)
    if not count or not rate or not took:
        said = next((x for x in text.splitlines() if "FATAL" in x or "error" in x), text[-300:])
        return {"tps": 0, "error": said.strip()[:300], "p50_ms": None, "p95_ms": None, "p99_ms": None}

    def at(share):
        return took[min(len(took) - 1, int(len(took) * share))] / 1000

    return {"tps": float(rate[1]), "transactions": int(count[1]), "failed": int(failed[1]) if failed else 0,
            "p50_ms": at(0.5), "p95_ms": at(0.95), "p99_ms": at(0.99), "max_ms": took[-1] / 1000}


def phase(db, bucket, workload, clients, seconds, drain_seconds):
    """One measured run and the archive's catching up after it."""
    lsn0, ck0, (arch0, fail0), req0 = wal_lsn(db), checkpoints(db), archived(db), bucket.counts()
    start_sampler(db)
    began = time.time()
    result = pgbench(db, workload, clients, seconds)
    ended = time.time()
    lsn1, ck1 = wal_lsn(db), checkpoints(db)
    # Until no segment waits (the one being written never does), or drain_seconds.
    drained = None
    while time.time() - ended < drain_seconds:
        time.sleep(2)
        tail = machine("tail -n 1 /run/wal-sample.txt", check=False).stdout.split()
        if len(tail) == 5 and int(tail[1]) == 0:
            drained = round(time.time() - ended, 1)
            break
    samples = stop_sampler()
    (arch1, fail1), req1 = archived(db), bucket.counts()
    during = [s for s in samples if s[0] <= ended + 0.5] or samples
    tick = int(machine("getconf CLK_TCK").stdout.strip() or 100)
    cpu_all = (during[-1][2] - during[0][2]) / 1e6 if len(during) > 1 else None
    cpu_arch = (during[-1][3] - during[0][3]) / tick if len(during) > 1 else None
    took = ended - began
    segments = arch1 - arch0
    requests = {k: v - req0.get(k, 0) for k, v in req1.items() if v - req0.get(k, 0)}
    return {
        **result, "seconds": round(took, 1),
        "wal_mib_s": round((lsn1 - lsn0) / 1048576 / took, 2),
        "cpu_postgres_s": None if cpu_all is None else round((cpu_all - (cpu_arch or 0)) / took, 3),
        "cpu_archive_s": None if cpu_arch is None else round(cpu_arch / took, 3),
        "ready_end": during[-1][1] if during else None,
        "ready_max": max((s[1] for s in samples), default=None),
        "drained_s": drained,
        "disk_mib": round((samples[-1][4] - samples[0][4]) / 1048576, 1) if len(samples) > 1 else None,
        "archived": segments, "archive_failed": fail1 - fail0,
        "requests": requests, "requests_per_segment": round(sum(requests.values()) / segments, 1) if segments else None,
        "checkpoints": None if ck0 is None or ck1 is None else ck1 - ck0,
    }


def setup(state, p, tag=""):
    owner = drive.sign_in(os.environ["ADMIN_EMAIL"], open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip(),
                          state["totp_secret"])
    machine("umask 077; : > /root/one-server/wal-pgpass")
    dbs = [Database(owner, state["workspace"], v, p["scale"], tag) for v in p["variants"]]
    # pgbench -i with the archive off left nothing waiting; the base backups the agent plans come now.
    time.sleep(60)
    return owner, dbs


def run(state_path, plan_path, out_path):
    state, p = json.load(open(state_path)), plan(plan_path)
    if not p["workloads"]:
        print("no workloads in the plan: only the quiet databases", flush=True)
        return
    owner, dbs = setup(state, p)
    bucket = Bucket()
    print(f"the bucket's counters: {'read' if bucket.ok else 'not readable'}", flush=True)
    with open(out_path, "a", buffering=1) as out:
        out.write(json.dumps({"databases": {d.v["name"]: {"id": d.id, "segment_mib": d.v.get("segment", 1)} for d in dbs}}) + "\n")
        for turn in range(p["rounds"]):
            first = turn % len(dbs)
            for db in dbs[first:] + dbs[:first]:
                for workload in db.v.get("workloads", p["workloads"]):
                    for clients in CLIENTS.get(workload, p["clients"]):
                        r = phase(db, bucket, workload, clients, p["seconds"], p["drain_seconds"])
                        line = {"round": turn + 1, "variant": db.v["name"], "workload": workload, "clients": clients, **r}
                        out.write(json.dumps(line) + "\n")
                        print(f"{turn + 1} {db.v['name']}: {workload} {clients}: {r['tps']:.0f} tps, p50 {r['p50_ms']} p99 {r['p99_ms']} ms, "
                              f"WAL {r['wal_mib_s']} MiB/s, ready max {r['ready_max']} end {r['ready_end']}, drained {r['drained_s']} s, "
                              f"{r['requests_per_segment']} requests/segment, checkpoints {r['checkpoints']}", flush=True)


def idle(state_path, plan_path, out_path):
    """Thirty small requests a minute for idle_minutes on each variant at once: disk written, memory."""
    state, p = json.load(open(state_path)), plan(plan_path)
    # Databases of their own: the busy ones of `run` keep their projects' names.
    owner, dbs = setup(state, dict(p, scale=1), tag="idle ")
    minutes = int(p["idle_minutes"])

    def look(db):
        stat = machine(f"""cg={db.cgroup}
echo "$(awk '{{for (i = 2; i <= NF; i++) if ($i ~ /^wbytes=/) {{sub("wbytes=", "", $i); s += $i}}}} END {{print s + 0}}' $cg/io.stat) \
$(cat $cg/memory.current) $(sed -n 's/^file //p' $cg/memory.stat) $(sed -n 's/^anon //p' $cg/memory.stat)" """).stdout.split()
        return [int(x) for x in stat]

    before = {db.id: look(db) for db in dbs}
    began = time.time()
    for minute in range(minutes):
        for _ in range(30):
            for db in dbs:
                db.sql(INSERT.strip().rstrip(";") + "; SELECT count(*) FROM wal_bench WHERE id > 0")
            time.sleep(max(0, 2 - 0.1 * len(dbs)))
        print(f"idle: minute {minute + 1} of {minutes}", flush=True)
    took = time.time() - began
    with open(out_path, "a", buffering=1) as out:
        for db in dbs:
            b, a = before[db.id], look(db)
            line = {"idle": db.v["name"], "minutes": round(took / 60, 1),
                    "disk_mib_h": round((a[0] - b[0]) / 1048576 / took * 3600, 1),
                    "memory_mib": round(a[1] / 1048576, 1), "cache_mib": round(a[2] / 1048576, 1),
                    "anon_mib": round(a[3] / 1048576, 1), "archived": archived(db)[0]}
            out.write(json.dumps(line) + "\n")
            print(json.dumps(line), flush=True)


def middle(values):
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def report(plan_path, out_path):
    p = plan(plan_path)
    lines = [json.loads(x) for x in open(out_path) if x.strip()]
    print(f"## Writes with the WAL archive: {len(p['variants'])} variants in turns, {p['rounds']} rounds, {p['seconds']} s each\n")
    print("Medians of the rounds. CPU in seconds a second (1.0 = one core): Postgres, and the archive (WAL-G, as the "
          "archiver's children). `.ready`: segments waiting for the archive, the most during the run and at its end; "
          "drained: seconds after the run until none waited (blank: not within the limit).\n")
    print("| Variant | load | clients | tps | p50 ms | p95 ms | p99 ms | WAL MiB/s | CPU Postgres | CPU archive | .ready max | .ready end | drained s | requests/segment | checkpoints |")
    print("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    rows = [x for x in lines if "workload" in x]
    for workload in dict.fromkeys(x["workload"] for x in rows):
        for clients in sorted({x["clients"] for x in rows if x["workload"] == workload}):
            for v in p["variants"]:
                runs = [x for x in rows if (x["workload"], x["clients"], x["variant"]) == (workload, clients, v["name"])]
                if not runs:
                    continue

                def m(key, fmt="{:.1f}"):
                    value = middle([x.get(key) for x in runs])
                    return "" if value is None else fmt.format(value)

                error = next((x["error"] for x in runs if x.get("error")), "")
                print(f"| {v['name']} | {workload} | {clients} | {m('tps', '{:.0f}')}{' (' + error[:60] + ')' if error else ''} | "
                      f"{m('p50_ms', '{:.2f}')} | {m('p95_ms', '{:.2f}')} | {m('p99_ms', '{:.2f}')} | {m('wal_mib_s')} | "
                      f"{m('cpu_postgres_s', '{:.2f}')} | {m('cpu_archive_s', '{:.2f}')} | {m('ready_max', '{:.0f}')} | "
                      f"{m('ready_end', '{:.0f}')} | {m('drained_s', '{:.0f}')} | {m('requests_per_segment')} | {m('checkpoints', '{:.0f}')} |")
    idles = [x for x in lines if "idle" in x]
    if idles:
        print("\n### Thirty small requests a minute\n")
        print("| Variant | minutes | disk written MiB/h | memory MiB | of it cache | anon | segments archived |")
        print("| --- | ---: | ---: | ---: | ---: | ---: | ---: |")
        for x in idles:
            print(f"| {x['idle']} | {x['minutes']} | {x['disk_mib_h']} | {x['memory_mib']} | {x['cache_mib']} | {x['anon_mib']} | {x['archived']} |")


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] in ("run", "idle"):
        {"run": run, "idle": idle}[sys.argv[1]](*sys.argv[2:])
    elif len(sys.argv) == 4 and sys.argv[1] == "report":
        report(*sys.argv[2:])
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
