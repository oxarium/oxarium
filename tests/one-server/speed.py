#!/usr/bin/env python3
"""Compares variants of the installed server by speed: throughput, latency and the CPU time that a
request costs in each service. The variants take turns on one machine, round after round, so that a
slow minute of the runner meets all of them.

  speed.py run STATE.json COMPARE.json OUT.jsonl
  speed.py report COMPARE.json OUT.jsonl          the result as Markdown

COMPARE.json (every key but `variants` has a default):
  {"rounds": 3, "seconds": 12, "clients": [10, 60, 600], "workloads": ["api", "user", "database"],
   "variants": [{"name": "main"},
                {"name": "another build", "backend": "<directory under BACKENDS>"},
                {"name": "more connections", "env": {"DB_MAX_CONNECTIONS": "10"}},
                {"name": "more buffers", "postgres": {"shared_buffers": "32MB"}},
                {"name": "CPU shared, not capped", "cpu_caps": false},
                {"name": "edge not tracked", "track_edge": false},
                {"name": "a larger table", "sysctl": {"net.netfilter.nf_conntrack_max": 65536}},
                {"name": "a cache of 2 GiB", "db_memory_mb": 2048},
                {"name": "huge pages", "huge_pages": "always"}]}
The first variant is the one the others are compared with. `env` goes to the control plane, `postgres`
to the control plane's own Postgres. `cpu_caps: false` takes the CPU caps off the agent's containers
(both routers, the databases, the app) and gives the routers more weight. `track_edge: false` keeps
the connections to ports 80 and 443 out of the firewall's table of connections. `sysctl` sets the
machine's kernel; another variant gets the machine's own values back. `db_memory_mb` is the memory limit
of the user databases, their cache of the disk included. `huge_pages` (always, madvise or never) restarts the
whole machine with that setting of the kernel; "madvise+64kB" also gives every program pages of that size. A variant may name its own `workloads`.
`database_scale` (beside `rounds`, default 2) is the size of `database`'s tables, 15 MB each: 45 is a
database larger than the memory a small one gets.

The workloads, each with as many clients as `clients` says, all in a loop with one request at a time:
  api        an API call with a token: the control plane and its own Postgres, through the edge
  user       a signed-in end user asks who they are: the control plane, the Postgres router and the
             Workspace DB, through the edge
  refresh    signed-in end users get their next tokens, each client with a session of its own
  signin     an end user signs in with a password, which is mostly one hash: always with 1 and 10 clients,
             as a server refuses more hashes than it has room for
  meta       the console's public settings: the edge and the control plane, no database
  connect    the same, and every request opens a connection of its own (TLS included; the latency
             begins when the connection is open)
  database   pgbench's select on the app's database as the app's own login, through the Postgres
             router (on the machine itself: nobody outside reaches that router)

env: as drive.py, and BACKENDS (the directory with the variants' binaries on the machine).
"""
import concurrent.futures
import importlib.util
import json
import os
import re
import secrets
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("drive", os.path.join(HERE, "drive.py"))
drive = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(drive)

BACKENDS = os.environ.get("BACKENDS", "/opt/oxarium-speed")
DEFAULTS = {"rounds": 3, "seconds": 12, "clients": [10, 60, 600], "workloads": ["api", "user", "database"]}
CLIENTS = {"signin": [1, 10]}
# How many end users the clients of `signin` take turns at.
CROWD = 20
SERVICES = [
    ("backend", "control plane"),
    ("postgres", "its Postgres"),
    ("http_router", "HTTP router"),
    ("router", "Postgres router"),
    ("user_database", "user databases"),
]
ON_VM = ["ssh", "-i", os.environ.get("SSH_KEY", "key"), "-p", "2222", "-o", "StrictHostKeyChecking=no",
         "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", "-o", "ControlMaster=auto",
         "-o", "ControlPath=/tmp/one-server-%C", "-o", "ControlPersist=900", "debian@127.0.0.1"]


def machine(script, check=True, timeout=300):
    """Runs a shell script on the machine as root; what it printed."""
    done = subprocess.run([*ON_VM, "sudo sh -s"], input=script, capture_output=True, text=True, timeout=timeout)
    if check and done.returncode:
        raise RuntimeError(f"on the machine: exit {done.returncode}: {done.stderr[-1500:]}")
    return done


def clients_of(c, workload):
    return CLIENTS.get(workload, c["clients"])


def comparison(path):
    c = {**DEFAULTS, **json.load(open(path))}
    names = [v["name"] for v in c["variants"]]
    if len(set(names)) != len(names):
        raise SystemExit("two variants have the same name")
    for v in c["variants"]:
        # They become files that a root shell writes: names and plain values only.
        for name, value in v.get("env", {}).items():
            if not re.fullmatch(r"[A-Z][A-Z0-9_]*", name) or not re.fullmatch(r"[A-Za-z0-9_.:/@-]*", str(value)):
                raise SystemExit(f"{v['name']}: env {name}")
        for name, value in v.get("postgres", {}).items():
            if not re.fullmatch(r"[a-z_]+", name) or not re.fullmatch(r"[A-Za-z0-9_.]+", str(value)):
                raise SystemExit(f"{v['name']}: postgres {name}")
        if not re.fullmatch(r"[a-z0-9-]*", v.get("backend", "")):
            raise SystemExit(f"{v['name']}: backend")
        for name, value in v.get("sysctl", {}).items():
            if not re.fullmatch(r"net(\.[a-z0-9_]+)+", name) or not re.fullmatch(r"[0-9]+", str(value)):
                raise SystemExit(f"{v['name']}: sysctl {name}")
        if not re.fullmatch(r"(always|madvise|never)(\+(16|32|64|128|256|512|1024)kB)*", v.get("huge_pages", "always")):
            raise SystemExit(f"{v['name']}: huge_pages")
        for key in ("cpu_caps", "track_edge"):
            if not isinstance(v.get(key, True), bool):
                raise SystemExit(f"{v['name']}: {key}")
    return c


def track_edge(on):
    """Whether the firewall keeps an entry for every connection to the edge (the kernel's table is
    small on a small machine, and an entry stays for two minutes after its connection)."""
    rules = "" if on else """table inet one_server_speed {
  chain in { type filter hook prerouting priority raw; policy accept; tcp dport { 80, 443 } fib daddr type local notrack; }
  chain out { type filter hook output priority raw; policy accept; tcp sport { 80, 443 } fib saddr type local notrack; }
}
"""
    machine(f"nft -f - <<'RULES'\ntable inet one_server_speed\ndelete table inet one_server_speed\n{rules}RULES\n")


def sysctls(wanted):
    """The kernel's settings of a variant, over the machine's own (remembered at the first change)."""
    lines = "".join(f"set_one {name} {value}\n" for name, value in wanted.items())
    machine(f"""set -eu
saved=/run/one-server-sysctl
touch "$saved"
while read -r name value; do sysctl -qw "$name=$value"; done < "$saved"
set_one() {{
  grep -q "^$1 " "$saved" || echo "$1 $(sysctl -n "$1")" >> "$saved"
  sysctl -qw "$1=$2"
}}
{lines}""")


def table_empties():
    """Until the connections of the variant before have left the firewall's table (two minutes)."""
    machine("""for _ in $(seq 1 150); do
  [ "$(cat /proc/sys/net/netfilter/nf_conntrack_count)" -lt 500 ] && exit 0; sleep 1
done""", check=False)


def cpu_caps(on):
    """The agent's containers with the CPU caps the agent gave them (remembered when they are first
    seen), or without any: then their weights share a busy machine, the routers' above the others'."""
    machine(f"""set -eu
mkdir -p /run/one-server-caps
for dir in /sys/fs/cgroup/oxarium/*/; do
  saved=/run/one-server-caps/$(basename "$dir")
  [ -e "$saved" ] || cat "$dir/cpu.max" "$dir/cpu.weight" > "$saved"
  cap=$(sed -n 1p "$saved") weight=$(sed -n 2p "$saved")
  if [ {'yes' if on else 'no'} = no ]; then
    cap=max weight=100
    for pid in $(cat "$dir/cgroup.procs"); do
      case "$(readlink "/proc/$pid/exe" || true)" in */oxarium-router|*/oxarium-http-router) weight=2000;; esac
    done
  fi
  echo "$cap" > "$dir/cpu.max"
  echo "$weight" > "$dir/cpu.weight"
done
""")


def db_memory(mb):
    """The user databases' memory limit in MiB (None: the one the agent gave them). What a database
    does not need for itself is its cache of the disk, so this is how much of a large one is in memory."""
    machine(f"""set -eu
mkdir -p /run/one-server-memory
for dir in /sys/fs/cgroup/oxarium/*/; do
  first=$(head -n 1 "$dir/cgroup.procs")
  [ -n "$first" ] && [ "$(cat "/proc/$first/comm")" = postgres ] || continue
  saved=/run/one-server-memory/$(basename "$dir")
  [ -e "$saved" ] || cat "$dir/memory.max" > "$saved"
  {f'echo {int(mb) << 20}' if mb else 'cat "$saved"'} > "$dir/memory.max"
  echo "$(basename "$dir"): memory.max $(cat "$dir/memory.max")"
done
""")


def settled(name):
    """Until the agent has carried out what this control plane asks of it: another version may word a
    router's or a database's spec differently, and then the agent starts that container again."""
    since, seen = 0, None
    for _ in range(150):
        now = machine("for d in /sys/fs/cgroup/oxarium/*/; do echo \"$(basename \"$d\") $(head -n 1 \"$d/cgroup.procs\")\"; done").stdout
        since, seen = (since + 1, seen) if now == seen else (0, now)
        if since == 15:
            return
        time.sleep(1)
    raise RuntimeError(f"{name}: the agent's containers keep changing")


def reboot(mode):
    """Restarts the machine; its kernel gives out transparent huge pages like this from the start, to every program."""
    boot = "cat /proc/sys/kernel/random/boot_id"
    thp = "/sys/kernel/mm/transparent_hugepage"
    mode, *sizes = mode.split("+")
    wants = {f"{thp}/enabled": mode, **{f"{thp}/hugepages-{size}/enabled": "always" for size in sizes}}
    lines = "\n".join(f"w {path} - - - - {value}" for path, value in wants.items())
    before = machine(f"""set -eu
echo '{lines}' > /etc/tmpfiles.d/zz-one-server-speed.conf
{boot}
sync
systemd-run -q --on-active=1 systemctl reboot
""").stdout.strip()
    subprocess.run([*ON_VM[:-1], "-O", "exit", ON_VM[-1]], capture_output=True)

    def back():
        try:
            now = machine(boot, check=False, timeout=20)
        except subprocess.TimeoutExpired:
            return False
        return now.returncode == 0 and now.stdout.strip() not in ("", before)

    drive.wait("the machine after its restart", back, seconds=180, every=2)
    # An answer on SSH is not the end of the start: a service restarted while systemd still starts it is "canceled".
    # Only what a variant restarts has to be up: a timer's job (apt, man-db) may still run then.
    machine("""timeout 150 systemctl is-system-running --wait
for _ in $(seq 60); do
  systemctl list-jobs --no-legend | grep -qE ' (oxarium|postgresql|containerd)' || exit 0
  sleep 1
done
systemctl list-jobs >&2
exit 1""", timeout=230)
    said = machine("""set -eu
card=$(grep -l 52:54:00:09:00:02 /sys/class/net/*/address | cut -d/ -f5)
ip addr add 10.9.0.2/24 dev "$card" && ip link set "$card" up
grep -H . /sys/kernel/mm/transparent_hugepage/enabled /sys/kernel/mm/transparent_hugepage/hugepages-*/enabled""").stdout
    has = dict(line.split(":", 1) for line in said.splitlines())
    others = [path for path in has if "hugepages-" in path and "hugepages-2048kB" not in path and path not in wants]
    if any(f"[{value}]" not in has.get(path, "") for path, value in wants.items()) or any("[never]" not in has[p] for p in others):
        raise RuntimeError(f"huge pages are not {wants}:\n{said}")


def switch(variant):
    """The machine runs this variant from here on: its binary, its settings, its Postgres."""
    if variant.get("huge_pages"):
        reboot(variant["huge_pages"])
    table_empties()  # a full table drops the first connection to the new control plane too
    env = "".join(f"{k}={v}\n" for k, v in variant.get("env", {}).items())
    settings = "".join(f"{k} = {v}\n" for k, v in variant.get("postgres", {}).items())
    binary = f"{BACKENDS}/{variant['backend']}/oxarium-backend" if variant.get("backend") else "/opt/oxarium/current/oxarium-backend"
    machine(f"""set -eu
install -d /etc/systemd/system/oxarium-backend.service.d
printf '%s' '{env}' > /etc/oxarium/speed.env
printf '[Service]\\nEnvironmentFile=/etc/oxarium/speed.env\\nExecStart=\\nExecStart={binary} serve\\n' \\
  > /etc/systemd/system/oxarium-backend.service.d/zz-speed.conf
cluster=$(ls -d /etc/postgresql/*/main)
printf '%s' '{settings}' > "$cluster/conf.d/zz-speed.conf"
chmod 0644 "$cluster/conf.d/zz-speed.conf"
systemctl daemon-reload
systemctl stop oxarium-backend
systemctl restart "postgresql@$(basename "$(dirname "$cluster")")-main" </dev/null
systemctl start oxarium-backend
""")
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=drive.tls()))

    def healthy():
        try:
            with opener.open(f"{drive.CONSOLE}/healthz", timeout=5) as resp:
                return resp.status == 200
        except OSError:
            return False

    drive.wait(f"the control plane as {variant['name']}", healthy, seconds=120, every=1)
    settled(variant["name"])
    cpu_caps(variant.get("cpu_caps", True))
    db_memory(variant.get("db_memory_mb"))
    track_edge(variant.get("track_edge", True))
    sysctls(variant.get("sysctl", {}))
    drive.wait(f"the edge as {variant['name']}", healthy, seconds=60, every=1)
    for name, value in variant.get("postgres", {}).items():
        said = machine(f"runuser -u postgres -- psql -XqAt -c 'SHOW {name}' </dev/null").stdout.strip()
        if said != str(value):
            raise RuntimeError(f"{variant['name']}: {name} is {said}, not {value}")


class EndUser:
    """One signed-in end user of the app. Its access token lives ten minutes: `fresh` gets the next."""

    def __init__(self, state, email=None):
        self.state = state
        self.email = email or state["visitors"][0]
        self.opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=drive.tls()))
        self.session, _ = drive.end_user_sign_in(state, self.opener, self.email)
        self.password = None

    def call(self, method, path, body, token=None):
        headers = {"apikey": self.state["ref"], "Content-Type": "application/json", "User-Agent": drive.BROWSER}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(self.state["api_host"] + path, data=json.dumps(body).encode(), method=method, headers=headers)
        for left in range(4, -1, -1):
            try:
                with self.opener.open(req, timeout=30) as resp:
                    return json.loads(resp.read())
            except urllib.error.HTTPError as e:
                said = e.read(300).decode(errors="replace")
                print(f"{method} {path}: {e.code} {said} (server {e.headers.get('Server')}, retry after {e.headers.get('Retry-After')})", flush=True)
                if e.code != 503 or not left:
                    raise
                time.sleep(1)

    def fresh(self):
        self.session = self.call("POST", "/auth/v1/token?grant_type=refresh_token", {"refresh_token": self.session["refresh_token"]})
        return self.session["access_token"]

    def sign_in(self):
        """The body of a sign-in with a password (which this end user gets here, the first time)."""
        if self.password is None:
            password = secrets.token_urlsafe(24)
            self.call("PUT", "/auth/v1/user", {"password": password}, self.fresh())
            self.password = password
        return {"email": self.email, "password": self.password}

    def refresh_tokens(self, count):
        """Those of as many new sessions."""
        body = self.sign_in()
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            return list(pool.map(lambda _: self.call("POST", "/auth/v1/token?grant_type=password", body)["refresh_token"], range(count)))


def cpu():
    return json.loads(machine("python3 -I -B /root/one-server/pss.py --cpu").stdout)


def wrk(url, headers, clients, seconds, bodies=None, tokens=None, say=False):
    with tempfile.TemporaryDirectory() as d:  # 0700
        files = {"WRK_HEADERS": "".join(f"{k}: {v}\n" for k, v in headers.items())}
        if bodies:
            files["WRK_BODIES"] = "".join(f"{json.dumps(b)}\n" for b in bodies)
        if tokens:
            files["WRK_TOKENS"] = "".join(f"{t}\n" for t in tokens)
        for name, text in files.items():
            with open(os.path.join(d, name), "w") as f:
                f.write(text)
        done = subprocess.run(
            ["wrk", "-t", str(min(2, clients)), "-c", str(clients), "-d", f"{seconds}s", "--timeout", "10s",
             "-s", os.path.join(HERE, "speed.lua"), url],
            env={**os.environ, **{name: os.path.join(d, name) for name in files}, **({"WRK_SAY": "1"} if say else {})},
            capture_output=True, text=True, timeout=seconds + 60,
        )
    line = next((x for x in done.stdout.splitlines() if x.startswith("RESULT ")), None)
    if line is None:
        raise RuntimeError(f"wrk: {done.stdout[-500:]} {done.stderr[-500:]}")
    for said in (x for x in done.stdout.splitlines() if x.startswith("REFUSED ")):
        print(f"  {said}", flush=True)
    r = json.loads(line.removeprefix("RESULT "))
    return {
        "ok": r["requests"] - r["refused"], "refused": r["refused"], "broken": r["broken"], "seconds": r["seconds"],
        **{f"{p}_ms": r[p] / 1000 for p in ("p50", "p95", "p99", "max")},
    }


class Bench:
    """pgbench on the machine, through the Postgres router, as the app's own login."""

    PGBENCH = "PGPASSFILE=/root/one-server/pgpass $(ls -d /usr/lib/postgresql/*/bin | tail -n 1)/pgbench"

    def __init__(self, state, scale):
        owner = drive.sign_in(os.environ["ADMIN_EMAIL"], open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip(),
                              state["totp_secret"])
        logins = {
            role: owner.call("POST", f"/v1/databases/{state['database']}/connection/reveal", {"role": role})
            for role in ("app", "migration")
        }
        self.user = logins["app"]["user"]
        heard = machine("ss -ltnpH | grep oxarium-router | awk '{print $4}' | grep ':5432$'").stdout.split()
        if len(heard) != 1:
            raise RuntimeError(f"the Postgres router listens on {heard}")
        self.host = heard[0].rsplit(":", 1)[0]
        entries = "".join(f"{self.host}:5432:main:{one['user']}:{one['password']}\n" for one in logins.values())
        machine(f"umask 077; cat > /root/one-server/pgpass <<'PASS'\n{entries}PASS\n")
        # Scale 2 is 200,000 accounts, ~30 MB: more than a small database's shared buffers, all of it in memory.
        # A large one is written without WAL, which would need as much disk again.
        machine(f"{self.PGBENCH} -h {self.host} -U {logins['migration']['user']} -i -q -s {int(scale)} "
                f"{'--unlogged-tables' if scale > 10 else ''} main 2>&1", timeout=1200)

    def run(self, clients, seconds):
        done = machine(f"""rm -rf /run/one-server-pgbench; mkdir -p /run/one-server-pgbench; ulimit -n 8192
{self.PGBENCH} -h {self.host} -U {self.user} -n -S -M prepared -c {clients} -j 2 -T {seconds} \\
  --log --sampling-rate=0.25 --log-prefix=/run/one-server-pgbench/t main 2>&1
echo "exit $?"
cat /run/one-server-pgbench/t.* 2>/dev/null | awk '{{print "T", $3}}'
rm -rf /run/one-server-pgbench""", check=False, timeout=seconds + 120)
        text = done.stdout
        took = sorted(int(x.split()[1]) for x in text.splitlines() if x.startswith("T "))
        count = re.search(r"transactions actually processed: (\d+)", text)
        rate = re.search(r"^tps = ([0-9.]+)", text, re.M)
        if not count or not rate or not took:
            said = next((x for x in text.splitlines() if "FATAL" in x or "error" in x), text[-300:])
            return {"ok": 0, "refused": clients, "broken": 0, "seconds": seconds, "error": said.strip()[:300],
                    **{f"{p}_ms": None for p in ("p50", "p95", "p99", "max")}}

        def at(share):
            return took[min(len(took) - 1, int(len(took) * share))] / 1000

        return {"ok": int(count[1]), "refused": 0, "broken": 0, "seconds": int(count[1]) / float(rate[1]),
                "p50_ms": at(0.5), "p95_ms": at(0.95), "p99_ms": at(0.99), "max_ms": took[-1] / 1000}


def run(state_path, compare_path, out_path):
    state, c = json.load(open(state_path)), comparison(compare_path)
    wanted = {w for v in c["variants"] for w in v.get("workloads", c["workloads"])}
    person = EndUser(state) if wanted & {"user", "refresh", "signin"} else None
    # Each client signs in as somebody else: one user's passwords are only checked a few at a time.
    crowd = [EndUser(state, f"signin{i}@{drive.DOMAIN}") for i in range(CROWD)] if "signin" in wanted else []
    scale = int(c.get("database_scale", 2))
    bench = Bench(state, scale) if "database" in wanted else None

    def prepared(workload, clients):
        """What a run needs and does not measure."""
        if workload == "signin":
            return {"bodies": [p.sign_in() for p in crowd]}
        if workload == "refresh":
            # Some to spare: wrk takes one to look at, and an answer that did not come brought none.
            return {"tokens": person.refresh_tokens(clients + clients // 5 + 10)}
        return {}

    def measured(workload, clients, seconds, token, extra):
        if workload == "database":
            return bench.run(clients, seconds)
        if workload in ("refresh", "signin"):
            grant = "password" if workload == "signin" else "refresh_token"
            return wrk(f"{state['api_host']}/auth/v1/token?grant_type={grant}",
                       {"apikey": state["ref"], "Content-Type": "application/json", "User-Agent": drive.BROWSER},
                       clients, seconds, say=True, **extra)
        url, headers = {
            "api": (f"{drive.CONSOLE}/v1/projects/{state['project']}", {"Authorization": f"Bearer {state['token']}"}),
            "user": (f"{state['api_host']}/auth/v1/user", {"apikey": state["ref"], "Authorization": f"Bearer {token}"}),
            "meta": (f"{drive.CONSOLE}/v1/meta", {}),
            "connect": (f"{drive.CONSOLE}/v1/meta", {"Connection": "close"}),
        }[workload]
        return wrk(url, headers, clients, seconds, say=workload == "user")

    with open(out_path, "a", buffering=1) as out:
        for turn in range(c["rounds"]):
            # Each round starts with another variant.
            first = turn % len(c["variants"])
            for variant in c["variants"][first:] + c["variants"][:first]:
                if "connect" in wanted:
                    table_empties()
                switch(variant)
                token = person.fresh() if person else None
                for workload in variant.get("workloads", c["workloads"]):
                    # Connections open, caches filled: a large database's takes a while.
                    measured(workload, 10, 45 if workload == "database" and scale > 10 else 3, token, prepared(workload, 10))
                    for clients in clients_of(c, workload):
                        extra = prepared(workload, clients)
                        before = cpu()
                        result = measured(workload, clients, c["seconds"], token, extra)
                        after = cpu()
                        line = {"round": turn + 1, "variant": variant["name"], "workload": workload, "clients": clients, **result,
                                "cpu_us": {k: v - before.get(k, 0) for k, v in after.items()}}
                        out.write(json.dumps(line) + "\n")
                        print(f"{turn + 1} {variant['name']}: {workload} {clients}: {result['ok'] / result['seconds']:.0f}/s, "
                              f"p50 {result['p50_ms']} p99 {result['p99_ms']} ms, refused {result['refused']}, broken {result['broken']}",
                              flush=True)
                memory = json.loads(machine("python3 -I -B /root/one-server/pss.py --once").stdout)
                out.write(json.dumps({"round": turn + 1, "variant": variant["name"], "memory_kib": memory["kib"]}) + "\n")


def middle(values):
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def held_back(runs):
    """What stood in the way during these runs: CPU caps that were used up, lost packets."""
    said = []
    for g, label in SERVICES:
        share = middle([x["cpu_us"].get(f"throttled_{g}", 0) / 1e6 / x["seconds"] for x in runs])
        if share and share >= 0.01:
            said.append(f"the CPU cap of the {label} held its threads {share:.2f} s back every second")
    for key, label in (("tcp_TCPTimeouts", "TCP timeouts"), ("tcp_ListenDrops", "connections dropped at a listener"),
                       ("tcp_TCPMemoryPressures", "times under TCP memory pressure"),
                       ("conntrack_drop", "packets dropped because the firewall's table of connections was full"),
                       ("conntrack_early_drop", "connections thrown out of the firewall's full table")):
        count = sum(x["cpu_us"].get(key, 0) for x in runs)
        if count:
            said.append(f"{count} {label}")
    # The routers open connections to what is behind them: few, as they keep them.
    opened = middle([x["cpu_us"].get("tcp_ActiveOpens", 0) / max(x["ok"], 1) * 1000 for x in runs])
    if opened and opened >= 1:
        said.append(f"{opened:.0f} connections opened on the machine for 1 000 answers")
    return "; ".join(said)


def report(compare_path, out_path):
    c = comparison(compare_path)
    lines = [json.loads(x) for x in open(out_path) if x.strip()]
    base = c["variants"][0]["name"]
    print(f"## Speed: {len(c['variants'])} variant(s) in turns, {c['rounds']} rounds, {c['seconds']} s each\n")
    print("Medians of the rounds; the range of the throughput in brackets. CPU is the time one answered request costs in "
          "a service, in microseconds. The percentages compare with the first variant.\n")
    slower = []
    for workload in dict.fromkeys(x["workload"] for x in lines if "workload" in x):
        for clients in clients_of(c, workload):
            rows = {}
            for variant in c["variants"]:
                runs = [x for x in lines if (x.get("workload"), x.get("clients"), x["variant"]) == (workload, clients, variant["name"])]
                if not runs:
                    continue
                rate = [x["ok"] / x["seconds"] for x in runs]
                rows[variant["name"]] = {
                    "rate": middle(rate), "low": min(rate), "high": max(rate),
                    **{p: middle([x[f"{p}_ms"] for x in runs]) for p in ("p50", "p95", "p99")},
                    "p99_high": max((x["p99_ms"] or 0) for x in runs),
                    "refused": sum(x["refused"] for x in runs), "broken": sum(x["broken"] for x in runs),
                    "all": sum(x["ok"] + x["refused"] for x in runs),
                    "error": next((x["error"] for x in runs if x.get("error")), None),
                    "cpu": {g: middle([x["cpu_us"].get(g, 0) / x["ok"] if x["ok"] else None for x in runs]) for g, _ in SERVICES},
                    "machine": middle([x["cpu_us"].get("machine_busy", 0) / x["ok"] if x["ok"] else None for x in runs]),
                    "held": held_back(runs),
                }
            if not rows:
                continue
            used = [(g, label) for g, label in SERVICES if any((r["cpu"][g] or 0) >= 1 for r in rows.values())]
            print(f"### `{workload}`, {clients} clients\n")
            print("| Variant | answers/s | | p50 ms | p95 ms | p99 ms | " + " | ".join(f"CPU {label}" for _, label in used)
                  + " | CPU machine | refused |")
            print("| --- | ---: | ---: | ---: | ---: | ---: |" + " ---: |" * len(used) + " ---: | ---: |")
            first = rows.get(base)
            for name, r in rows.items():
                def against(key):
                    if name == base or not first or not first[key] or not r[key]:
                        return ""
                    return f" ({(r[key] / first[key] - 1) * 100:+.0f} %)"

                def ms(key):
                    return "" if r[key] is None else f"{r[key]:.2f}{against(key)}"

                print(f"| {name} | {r['rate']:.0f} [{r['low']:.0f}–{r['high']:.0f}] | {against('rate').strip(' ()')} | {ms('p50')} | {ms('p95')} | {ms('p99')} | "
                      + " | ".join("" if r["cpu"][g] is None else f"{r['cpu'][g]:.0f}" for g, _ in used)
                      + f" | {'' if r['machine'] is None else format(r['machine'], '.0f')} | "
                      + (r["error"] or (f"{r['refused'] / r['all'] * 100:.1f} %" if r["refused"] else "0")) + " |")
                # Slower: worse than the first variant by more than 3 % (10 % for p99) in the middle of the
                # rounds, and worse than the first variant's own worst round.
                if name != base and first and first["rate"]:
                    if r["rate"] < 0.97 * first["rate"] and r["rate"] < first["low"]:
                        slower.append(f"{name}: `{workload}` with {clients} clients answers {against('rate').strip(' ()')} requests")
                    if r["p99"] and first["p99"] and r["p99"] > 1.1 * first["p99"] and r["p99"] > first["p99_high"]:
                        slower.append(f"{name}: `{workload}` with {clients} clients has a p99 of {against('p99').strip(' ()')}")
            notes = [f"- {name}: {r['held']}" for name, r in rows.items() if r["held"]]
            print("\n" + "\n".join(notes) + "\n" if notes else "")
    memory = {}
    for x in lines:
        if "memory_kib" in x:
            memory.setdefault(x["variant"], []).append(x["memory_kib"])
    print("### Memory right after a round (PSS, MiB, medians)\n")
    print("| Variant | " + " | ".join(label for _, label in SERVICES) + " |\n| --- |" + " ---: |" * len(SERVICES))
    for name, samples in memory.items():
        print(f"| {name} | " + " | ".join(f"{middle([s.get(g, 0) for s in samples]) / 1024:.1f}" for g, _ in SERVICES) + " |")
    print("\n**Slower than the first variant:** " + ("; ".join(slower) + "." if slower else "none."))


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "run":
        run(*sys.argv[2:])
    elif len(sys.argv) == 4 and sys.argv[1] == "report":
        report(*sys.argv[2:])
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
