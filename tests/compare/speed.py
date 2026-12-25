#!/usr/bin/env python3
"""The same calls of supabase-js, answered by Oxarium and by self-hosted Supabase on two machines of the same size
that take turns on one runner. While one is measured, the other is stopped (its processors, not its programs), so
neither pays for what the other does at rest, and a slow minute of the runner meets both.

  speed.py run STATE.json SUPABASE_DIR OUT.jsonl
  speed.py report OUT.jsonl                          the result as Markdown

Supabase is measured twice: `gateway`, the address its setup gives to its users, and `alone`, straight at its sign-in service
and at PostgREST while the rest of it, but for the database, is paused. Oxarium has one address, its own HTTPS edge;
Supabase's setup has no TLS of its own, so its lines leave that cost out.

The calls, each with as many clients as CLIENTS says, all in a loop with one request at a time:
  user      getUser: a signed-in user asks who they are
  refresh   refreshSession, each client with a session of its own
  signin    signInWithPassword, 20 users in turns: mostly one hash (Argon2id here, bcrypt there)
And of the Data API, all as one signed-in user, under row level security, on the same rows on both machines:
  row       from('orders').select('id, total, status').eq('id', …), one of the user's 1,000 after the other
            (the table has 100,000)
  page      the user's 100 newest orders
  embed     the 20 newest, each with the name of its customer
  insert    from('comments').insert({ body })
  insert100 from('comments').insert([…]) with 100 rows
  update    from('todos').update({ done }).eq('id', …), one of the user's 1,000 after the other
  rpc       rpc('order_total', { order_id }): a function that looks one order up
Before anything is measured both have to give the same answers to these.

Beside the whole machine's CPU time stands where it went: to each service and container, by their cgroups. What is left
of the whole is the kernel's own work and the look itself.

env: DOMAIN, CA, SSH_KEY, ADMIN_EMAIL, ADMIN_PASSWORD_FILE, MAIL_DIR as tests/one-server/drive.py; ROUNDS (3),
SECONDS_EACH (10), CALLS (those to measure, of the above; all).
"""
import base64
import importlib.util
import json
import os
import secrets
import socket
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("one", os.path.join(HERE, "../one-server/speed.py"))
one = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(one)

ROUNDS = int(os.environ.get("ROUNDS") or 3)
SECONDS = int(os.environ.get("SECONDS_EACH") or 10)
CLIENTS = {"signin": [1, 10]}
AUTH = ["user", "refresh", "signin"]
DATA = ["row", "page", "embed", "insert", "insert100", "update", "rpc"]
CALLS = (os.environ.get("CALLS") or " ".join(AUTH + DATA)).split()
# The orders and todos of the user who is measured.
KEYS = [n * 100 for n in range(1000)]
SELECTS = {
    "row": "/orders?select=id,total,status&id=eq.",
    "page": "/orders?select=id,total,status,created_at&order=created_at.desc&limit=100",
    "embed": "/orders?select=id,total,status,customers(name)&order=created_at.desc&limit=20",
}
# What the clients send, in turns (one.wrk).
SENT = {
    "row": {"paths": [SELECTS["row"] + str(key) for key in KEYS]},
    "insert": {"bodies": [{"body": f"A comment of the measurement, number {n}"} for n in range(100)]},
    "insert100": {"bodies": [[{"body": f"Comment {i} of the measurement's request {n}"} for i in range(100)] for n in range(10)]},
    "update": {"method": "PATCH", "paths": [f"/todos?id=eq.{key}" for key in KEYS],
               "bodies": [{"done": n // 2 % 2 == 0} for n in range(len(KEYS))]},
    "rpc": {"bodies": [{"order_id": key} for key in KEYS]},
}
# 100 owners with 10 customers, 1,000 orders and 1,000 todos each: the same rows on both machines, but for the id of
# the first owner, `:user`, who is measured. One statement each: Oxarium's console takes one at a time.
OWNER = "CASE WHEN n = 0 THEN ':user'::uuid ELSE md5('owner ' || n)::uuid END"
OWN = "owner = (SELECT auth.uid())"
TABLES = [
    "CREATE TABLE customers (id bigint PRIMARY KEY, owner uuid NOT NULL, name text NOT NULL)",
    "CREATE TABLE orders (id bigint PRIMARY KEY, owner uuid NOT NULL, customer_id bigint NOT NULL REFERENCES customers, "
    "total numeric(12, 2) NOT NULL, status text NOT NULL, created_at timestamptz NOT NULL)",
    "CREATE TABLE todos (id bigint PRIMARY KEY, owner uuid NOT NULL, title text NOT NULL, done boolean NOT NULL)",
    "CREATE TABLE comments (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, owner uuid NOT NULL DEFAULT auth.uid(), "
    "body text NOT NULL)",
    *(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" for table in ("customers", "orders", "todos", "comments")),
    *(f"CREATE POLICY own ON {table} FOR SELECT TO authenticated USING ({OWN})" for table in ("customers", "orders")),
    *(f"CREATE POLICY own ON {table} TO authenticated USING ({OWN}) WITH CHECK ({OWN})" for table in ("todos", "comments")),
    "GRANT SELECT ON customers, orders TO authenticated",
    "GRANT SELECT, UPDATE ON todos TO authenticated",
    "GRANT SELECT, INSERT ON comments TO authenticated",
    "CREATE FUNCTION order_total(order_id bigint) RETURNS numeric LANGUAGE sql STABLE "
    "AS 'SELECT total FROM public.orders WHERE id = order_id'",
    "GRANT EXECUTE ON FUNCTION order_total(bigint) TO authenticated",
    f"INSERT INTO customers SELECT n * 10 + c, {OWNER}, 'Customer ' || n * 10 + c FROM generate_series(0, 99) n, generate_series(0, 9) c",
    f"INSERT INTO orders SELECT o * 100 + n, {OWNER}, n * 10 + o % 10, (o % 977) + 0.95, (ARRAY['new', 'paid', 'sent'])[o % 3 + 1], "
    "timestamptz '2026-12-01 00:00+00' - o * interval '7 minutes' FROM generate_series(0, 99) n, generate_series(0, 999) o",
    f"INSERT INTO todos SELECT o * 100 + n, {OWNER}, 'Todo ' || o, false FROM generate_series(0, 99) n, generate_series(0, 999) o",
    "CREATE INDEX ON customers (owner)",
    "CREATE INDEX ON orders (owner, created_at DESC)",
    "CREATE INDEX ON orders (customer_id)",
    "ANALYZE customers, orders, todos",
]
# What both databases are set to, for the report: neither is changed for the measurement.
SETTINGS = ["server_version", "synchronous_commit", "fsync", "full_page_writes", "wal_level", "archive_mode", "wal_compression",
            "shared_buffers", "max_wal_size", "checkpoint_timeout", "max_connections"]
SHOW = f"SELECT name, current_setting(name) FROM pg_settings WHERE name IN ({', '.join(map(repr, SETTINGS))}) ORDER BY name"


WATCHED = {"dropped", "squeezed", "DevDrops", "ListenOverflows", "ListenDrops", "TCPReqQFullDoCookies", "TCPReqQFullDrop", "SyncookiesSent",
           "TCPTimeouts", "TCPSynRetrans", "RetransSegs", "TCPBacklogDrop", "TCPLossProbes", "TCPFastRetrans", "TCPSlowStartRetrans",
           "TCPRcvQDrop", "TCPZeroWindowDrop", "ActiveOpens", "PassiveOpens", "AttemptFails", "EstabResets", "OutRsts", "TW",
           "TCPAbortOnData", "TCPAbortOnTimeout", "TCPAbortOnClose", "TCPOFOQueue", "InErrs", "PruneCalled", "TCPDelivered"}


class Machine:
    """One of the two virtual machines."""

    def __init__(self, directory, port):
        self.control = os.path.join(directory, "qmp.sock")
        self.ssh = ["ssh", "-i", os.path.join(directory, "key"), "-p", str(port), "-o", "StrictHostKeyChecking=no", "-o",
                    "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", "-o", "ConnectTimeout=20", "debian@127.0.0.1"]

    def run(self, script, stdin=None):
        """Runs a command on the machine; what it printed."""
        done = subprocess.run([*self.ssh, script], input=stdin, capture_output=True, text=True, timeout=300)
        if done.returncode:
            raise RuntimeError(f"on the machine: exit {done.returncode}: {done.stderr[-1500:]}")
        return done.stdout

    def name_parts(self):
        """The machine's cgroups and what they are: a unit, a container of Docker's, or the program of one of Oxarium's."""
        said = self.run("sudo sh -c '" + r'''docker ps --no-trunc --format "{{.ID}} {{.Names}}" 2>/dev/null; echo
cd /sys/fs/cgroup && for d in oxarium/* system.slice/*; do
  [ -f "$d/cpu.stat" ] || continue
  p=$(find "$d" -name cgroup.procs -exec cat {} + | sort -n | sed -n 1p)
  [ -z "$p" ] || echo "$d $(basename "$(readlink "/proc/$p/exe")")"
done''' + "'")
        docker, _, groups = said.partition("\n\n") if not said.startswith("\n") else ("", "", said[1:])
        names = dict(line.split() for line in docker.splitlines())
        self.parts = {}
        for path, program in (line.split() for line in groups.splitlines()):
            unit = os.path.basename(path)
            container = unit.removeprefix("docker-").removesuffix(".scope")
            self.parts[path] = names.get(container) or (program if path.startswith("oxarium/") else unit.removesuffix(".service"))

    def busy(self):
        """The CPU time used so far, in seconds: by everything on the machine, and by each of its parts."""
        whole, *lines = self.run("head -n 1 /proc/stat; cd /sys/fs/cgroup && "
                                 "grep -Hs usage_usec oxarium/*/cpu.stat system.slice/*/cpu.stat || true").splitlines()
        user, nice, system, _idle, _iowait, irq, softirq = map(int, whole.split()[1:8])
        used = {}
        for line in lines:
            path, _, value = line.partition("/cpu.stat:usage_usec ")
            if path in self.parts:
                used[self.parts[path]] = used.get(self.parts[path], 0) + int(value) / 1e6
        return (user + nice + system + irq + softirq) / 100, used

    def counters(self):
        """What the kernel counted: in each network of the machine, and packets it had no room for."""
        said = self.run("sudo sh -c '" + r"""echo "== softnet"; cat /proc/net/softnet_stat
seen=" "
for p in 1 $(for d in /sys/fs/cgroup/oxarium/* /sys/fs/cgroup/system.slice/docker-*; do [ -d "$d" ] && find "$d" -name cgroup.procs -exec cat {} + | sort -n | sed -n 1p; done); do
  net=$(readlink /proc/$p/ns/net); case "$seen" in *" $net "*) continue;; esac; seen="$seen$net "
  echo "== $(basename "$(readlink /proc/$p/exe)")"; cat /proc/$p/net/netstat /proc/$p/net/snmp; grep -v face /proc/$p/net/dev | grep : | sed "s/^ */dev /"
done""" + "'")
        out, where, names = {}, None, None
        for line in said.splitlines():
            if line.startswith("== "):
                where = line[3:]
                while where in out:
                    where += "+"
                out[where] = {}
            elif where == "softnet":
                cells = [int(x, 16) for x in line.split()]
                out[where]["dropped"] = out[where].get("dropped", 0) + cells[1]
                out[where]["squeezed"] = out[where].get("squeezed", 0) + cells[2]
            elif line.startswith("dev "):
                cells = line[4:].replace(":", " ").split()
                out[where]["DevDrops"] = out[where].get("DevDrops", 0) + int(cells[4]) + int(cells[12])
            else:
                kind, *cells = line.split()
                if cells and not cells[0].lstrip("-").isdigit():
                    names = cells
                elif names:
                    out[where].update({n: int(v) for n, v in zip(names, cells)})
        return out

    def tell(self, command):
        """`stop` or `cont`: its processors, as QEMU's own console does it."""
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(20)
            s.connect(self.control)
            lines = s.makefile("rw")
            lines.readline()  # the greeting
            for name in ("qmp_capabilities", command):
                lines.write(json.dumps({"execute": name}) + "\n")
                lines.flush()
                while True:
                    said = json.loads(lines.readline())
                    if "error" in said:
                        raise RuntimeError(f"{name}: {said['error']}")
                    if "return" in said:
                        break


class Oxarium:
    ways = ["edge"]

    def __init__(self, state):
        self.state, self.machine = state, Machine(os.getcwd(), 2222)
        self.person = one.EndUser(state)
        self.opener = self.person.opener
        self.auth, self.rest = (f"{state['api_host']}/{part}/v1" for part in ("auth", "rest"))
        crowd = [one.EndUser(state, f"signin{i}@{one.drive.DOMAIN}") for i in range(one.CROWD if "signin" in CALLS else 0)]
        self.passwords = [p.sign_in() for p in crowd]
        self.renew()
        # This session stays for the whole run: a code of the second factor needs a clock that never stood still.
        self.console = one.drive.owner_of(state)
        print(f"Oxarium's Data API is on after {one.drive.data_api_on(self.console, state)} s", flush=True)
        prepare(self)

    def sql(self, statement):
        query = {"sql": statement, "read_only": False, "timeout_ms": 60_000}
        return self.console.call("POST", f"/v1/databases/{self.state['database']}/query", query)["rows"]

    def enter(self, way):
        pass

    def leave(self, way):
        pass

    def renew(self):
        """A token that is good for the next measurements (it lives ten minutes)."""
        self.token = self.person.fresh()

    def refresh_tokens(self, count):
        return self.person.refresh_tokens(count)

    def headers(self):
        return {"apikey": self.state["ref"], "User-Agent": one.drive.BROWSER, "Content-Type": "application/json"}


class Supabase:
    ways = ["gateway", "alone"]
    KEPT = ["supabase-db", "supabase-auth", "supabase-rest"]

    def __init__(self, directory):
        self.machine = Machine(directory, 2223)
        self.keys = dict(line.strip().split("=", 1) for line in open(os.path.join(directory, "keys")))
        self.opener = urllib.request.build_opener()
        self.passwords = [{"email": f"user{i}@{one.drive.DOMAIN}", "password": secrets.token_urlsafe(24)} for i in range(one.CROWD)]
        self.enter("gateway")
        one.drive.wait("Supabase's sign-in service", self.healthy, seconds=300)
        admin = {"Authorization": f"Bearer {self.keys['SERVICE_ROLE_KEY']}", "apikey": self.keys["SERVICE_ROLE_KEY"]}
        for person in self.passwords:
            self.call("POST", f"{self.auth}/admin/users", {**person, "email_confirm": True}, admin)
        self.renew()
        prepare(self)

    def healthy(self):
        try:
            return self.call("GET", f"{self.auth}/health", None, {"apikey": self.keys["ANON_KEY"]})
        except OSError:
            return False

    def call(self, method, url, body, headers):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json", **headers})
        with self.opener.open(req, timeout=30) as resp:
            return json.loads(resp.read())

    def sql(self, statement):
        done = self.machine.run("sudo docker exec -i supabase-db psql -XqAt -F '\t' -v ON_ERROR_STOP=1 -U postgres", statement)
        return [line.split("\t") for line in done.splitlines()]

    def others(self):
        names = self.machine.run("sudo docker ps --format '{{.Names}}'").split()
        return " ".join(sorted(set(names) - set(self.KEPT)))

    def enter(self, way):
        if way == "alone":
            self.machine.run(f"sudo docker pause {self.others()}")
        host = "http://10.9.1.2"
        self.auth = f"{host}:8000/auth/v1" if way == "gateway" else f"{host}:9999"
        self.rest = f"{host}:8000/rest/v1" if way == "gateway" else f"{host}:3000"

    def leave(self, way):
        if way == "alone":
            self.machine.run(f"sudo docker unpause {self.others()}")

    def renew(self):
        self.token = self.sign_in()["access_token"]

    def sign_in(self):
        return self.call("POST", f"{self.auth}/token?grant_type=password", self.passwords[0], {"apikey": self.keys["ANON_KEY"]})

    def refresh_tokens(self, count):
        with one.concurrent.futures.ThreadPoolExecutor(4) as pool:
            return list(pool.map(lambda _: self.sign_in()["refresh_token"], range(count)))

    def headers(self):
        return {"apikey": self.keys["ANON_KEY"], "Content-Type": "application/json"}


def subject(token):
    """Whose access token it is."""
    claims = token.split(".")[1]
    return uuid.UUID(json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4)))["sub"])


def prepare(system):
    """The tables with their rows, as a developer makes them on each system, and the API that serves them."""
    for statement in TABLES:
        system.sql(statement.replace(":user", str(subject(system.token))))
    if isinstance(system, Supabase):
        system.sql("NOTIFY pgrst, 'reload schema'")

    def served():
        status, rows = ask(system, "GET", SELECTS["embed"])
        return status == 200 and len(rows) == 20

    one.drive.wait(f"the Data API of {type(system).__name__}", served, seconds=60, every=1)


def ask(system, method, path, body=None, prefer=None):
    """One call of the Data API as the signed-in user: the status and the answer."""
    headers = {**system.headers(), "Authorization": f"Bearer {system.token}", **({"Prefer": prefer} if prefer else {})}
    data = None if body is None else json.dumps(body).encode()
    try:
        with system.opener.open(urllib.request.Request(system.rest + path, data=data, method=method, headers=headers), timeout=30) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as error:
        status, raw = error.code, error.read()
    return status, json.loads(raw) if raw else None


def answers(system):
    """What each call answers, and what the user must not see: another owner's order."""
    whole = "return=representation"
    return {
        "row": ask(system, "GET", SELECTS["row"] + "4200"),
        "another's row": ask(system, "GET", SELECTS["row"] + "4201"),
        "page": ask(system, "GET", SELECTS["page"]),
        "embed": ask(system, "GET", SELECTS["embed"]),
        "insert": ask(system, "POST", "/comments?select=body", SENT["insert"]["bodies"][0], whole),
        "insert100": ask(system, "POST", "/comments?select=body", SENT["insert100"]["bodies"][0], whole),
        "update": ask(system, "PATCH", "/todos?id=eq.4200&select=id,title,done", {"done": True}, whole),
        "another's todo": ask(system, "PATCH", "/todos?id=eq.4201&select=id,title,done", {"done": True}, whole),
        "rpc": ask(system, "POST", "/rpc/order_total", {"order_id": 4200}),
    }


def agree(systems):
    """Both answer every call, and alike: what is compared afterwards is the same work."""
    said = [answers(system) for system in systems]
    for call, first in said[0].items():
        if any(one_said[call] != first for one_said in said[1:]):
            raise RuntimeError(f"{call}: not the same answers: " + " and ".join(json.dumps(x[call])[:600] for x in said))
    first = said[0]
    right = first["row"] == (200, [{"id": 4200, "total": 42.95, "status": "new"}]) and first["another's row"] == (200, []) \
        and first["page"][0] == 200 and len(first["page"][1]) == 100 \
        and [row["customers"]["name"] for row in first["embed"][1]] == [f"Customer {n % 10}" for n in range(20)] \
        and first["insert"][0] == first["insert100"][0] == 201 and len(first["insert100"][1]) == 100 \
        and first["update"] == (200, [{"id": 4200, "title": "Todo 42", "done": True}]) \
        and first["another's todo"] == (200, []) and first["rpc"] == (200, 42.95)
    if not right:
        raise RuntimeError(f"alike, but not what the tables hold: {json.dumps(first)[:3000]}")
    print("both give the same answers to every call of the Data API", flush=True)


def address(system, call):
    """Where a call goes, and with which headers."""
    if call in ("refresh", "signin"):
        return f"{system.auth}/token?grant_type={'password' if call == 'signin' else 'refresh_token'}", system.headers()
    headers = {**system.headers(), "Authorization": f"Bearer {system.token}"}
    if call == "user":
        return f"{system.auth}/user", headers
    if call in ("page", "embed"):
        return system.rest + SELECTS[call], headers
    if call == "rpc":
        return f"{system.rest}/rpc/order_total", headers
    if call == "row":
        return system.rest, headers
    headers["Prefer"] = "return=minimal"
    if call == "update":
        return system.rest, headers
    # supabase-js names the columns of a list of rows.
    return system.rest + "/comments" + ("?columns=%22body%22" if call == "insert100" else ""), headers


def measured(system, call, clients, seconds):
    extra = SENT.get(call, {})
    if call == "signin":
        extra = {"bodies": system.passwords}
    elif call == "refresh":
        # Some to spare: wrk takes one to look at, and an answer that did not come brought none.
        extra = {"tokens": system.refresh_tokens(clients + clients // 5 + 10)}
    elif call in ("insert", "insert100"):
        # Who answered more before does not pay for a longer table now.
        system.sql("TRUNCATE comments")
    url, headers = address(system, call)
    seen = system.machine.counters()
    before, parts_before = system.machine.busy()
    result = one.wrk(url, headers, clients, seconds, say=True, **extra)
    after, parts_after = system.machine.busy()
    now = system.machine.counters()
    print("    " + "; ".join(f"{where}: " + ", ".join(f"{k} {v - seen.get(where, {}).get(k, 0)}" for k, v in c.items()
          if k in WATCHED and v != seen.get(where, {}).get(k, 0)) for where, c in now.items()), flush=True)
    count = max(result["ok"], 1)
    parts = {name: round((used - parts_before.get(name, 0)) / count * 1e6) for name, used in parts_after.items()}
    return {**result, "cpu_us": round((after - before) / count * 1e6), "parts_us": {k: v for k, v in parts.items() if v > 0}}


def run(state_path, supabase, out_path):
    unknown = set(CALLS) - set(AUTH + DATA)
    if unknown:
        raise SystemExit(f"no such call: {', '.join(sorted(unknown))}")
    systems = [Oxarium(json.load(open(state_path))), Supabase(os.path.join(os.getcwd(), supabase))]
    agree(systems)
    with open(out_path, "a", buffering=1) as out:
        for system in systems:
            out.write(json.dumps({"system": type(system).__name__, "settings": dict(system.sql(SHOW))}) + "\n")
            system.machine.tell("stop")
        for turn in range(ROUNDS):
            # Each round starts with the other one.
            for system in systems[turn % 2:] + systems[:turn % 2]:
                name = type(system).__name__
                system.machine.tell("cont")
                time.sleep(10)
                for way in system.ways:
                    system.enter(way)
                    system.machine.name_parts()
                    for call in CALLS:
                        system.renew()
                        measured(system, call, 10, 3)  # connections open, caches filled
                        for clients in CLIENTS.get(call, [10, 60, 600]):
                            result = measured(system, call, clients, SECONDS)
                            line = {"round": turn + 1, "system": name, "way": way, "call": call, "clients": clients, **result}
                            out.write(json.dumps(line) + "\n")
                            print(f"{turn + 1} {name} {way}: {call} {clients}: {result['ok'] / result['seconds']:.0f}/s, p50 {result['p50_ms']} "
                                  f"p99 {result['p99_ms']} ms, {result['cpu_us']} us, refused {result['refused']}, broken {result['broken']}", flush=True)
                    system.leave(way)
                system.machine.tell("stop")
    for system in systems:
        system.machine.tell("cont")


def report(path):
    lines = [json.loads(line) for line in open(path)]
    settings = {x["system"]: x["settings"] for x in lines if "settings" in x}
    lines = [x for x in lines if "round" in x]
    found = {}
    for x in lines:
        found.setdefault((x["call"], x["clients"], x["way"]), []).append(x)

    def of(call, clients, way, key):
        runs = found.get((call, clients, way), [])
        return statistics.median(x["ok"] / x["seconds"] if key == "rate" else x[key] for x in runs) if runs else None

    def cell(call, clients, way):
        rate = of(call, clients, way, "rate")
        if rate is None:
            return " | ".join(["-"] * 5)
        p50, p95, p99, cpu = (of(call, clients, way, key) for key in ("p50_ms", "p95_ms", "p99_ms", "cpu_us"))
        return f"{rate:,.0f} | {p50:.1f} | {p95:.1f} | {p99:.1f} | {cpu:,.0f}"

    ways = {"edge": "Oxarium", "gateway": "Supabase", "alone": "Supabase, straight at the service"}
    print(f"### The same calls, answered by Oxarium and by self-hosted Supabase\n\nMedian of {max((x['round'] for x in lines), default=0)} rounds. "
          "Answers per second, latency in ms, CPU time of the whole machine per answer in µs.\n")
    print("| Call | Clients | " + " | ".join(f"{name}: per s | p50 | p95 | p99 | CPU" for name in ways.values()) + " |")
    print("| --- | ---: |" + " ---: |" * 15)
    rows = {((AUTH + DATA).index(x["call"]), x["call"], x["clients"]) for x in lines}
    for _, call, clients in sorted(rows):
        print(f"| {call} | {clients} | " + " | ".join(cell(call, clients, way) for way in ways) + " |")
    print("\nWhere that CPU time went with 60 clients (10 at `signin`), µs per answer; parts under 2 % are left out:\n\n| Call | "
          + " | ".join(ways.values()) + " |\n| --- |" + " --- |" * len(ways))
    for _, call, clients in sorted(rows):
        if clients != (10 if call == "signin" else 60):
            continue
        cells = []
        for way in ways:
            runs, whole = found.get((call, clients, way), []), of(call, clients, way, "cpu_us")
            each = {name: statistics.median(x["parts_us"].get(name, 0) for x in runs) for x in runs for name in x["parts_us"]}
            cells.append(", ".join(f"{name} {used:,.0f}" for name, used in sorted(each.items(), key=lambda kv: -kv[1])
                                   if used >= 0.02 * whole) or "-")
        print(f"| {call} | " + " | ".join(cells) + " |")
    wrong = [f"{x['system']} {x['way']} {x['call']} {x['clients']}: refused {x['refused']}, broken {x['broken']}"
             for x in lines if x["refused"] or x["broken"]]
    print("\nRefused or broken: " + ("; ".join(wrong) if wrong else "none") + ".")
    if settings:
        print("\nThe databases as each system sets them:\n\n| | " + " | ".join(settings) + " |\n| --- |" + " --- |" * len(settings))
        for name in SETTINGS:
            print(f"| {name} | " + " | ".join(said.get(name, "-") for said in settings.values()) + " |")


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "run":
        run(*sys.argv[2:])
    elif len(sys.argv) == 3 and sys.argv[1] == "report":
        report(sys.argv[2])
    else:
        raise SystemExit(__doc__)
