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
  row       from('orders').select('id, total, status').eq('id', …), as a user, under row level security
  list      the user's 20 newest orders of 1,000 (the table has 100,000)
  embed     the same with the name of each order's customer
  insert    from('notes').insert({ body })
The last four are the Data API: Oxarium's is not measured until it is served.

env: DOMAIN, CA, SSH_KEY, ADMIN_EMAIL, MAIL_DIR as tests/one-server/drive.py; ROUNDS (3), SECONDS_EACH (10).
"""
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
AUTH, DATA = ["user", "refresh", "signin"], ["row", "list", "embed", "insert"]
SELECTS = {
    "list": "/orders?select=id,total,status,created_at&order=created_at.desc&limit=20",
    "embed": "/orders?select=id,total,status,customers(name)&order=created_at.desc&limit=20",
}
# 100 owners with 1,000 orders each; the first is the user who is measured.
TABLES = """
CREATE TABLE customers (id bigint PRIMARY KEY, owner uuid NOT NULL, name text NOT NULL);
CREATE TABLE orders (id bigint PRIMARY KEY, owner uuid NOT NULL, customer_id bigint NOT NULL REFERENCES customers,
  total numeric(12, 2) NOT NULL, status text NOT NULL, created_at timestamptz NOT NULL);
CREATE TABLE notes (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, owner uuid NOT NULL DEFAULT auth.uid(), body text NOT NULL);
ALTER TABLE customers ENABLE ROW LEVEL SECURITY;
ALTER TABLE orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE notes ENABLE ROW LEVEL SECURITY;
CREATE POLICY own ON customers FOR SELECT TO authenticated USING (owner = (SELECT auth.uid()));
CREATE POLICY own ON orders FOR SELECT TO authenticated USING (owner = (SELECT auth.uid()));
CREATE POLICY own ON notes FOR ALL TO authenticated USING (owner = (SELECT auth.uid())) WITH CHECK (owner = (SELECT auth.uid()));
GRANT SELECT ON customers, orders TO authenticated;
GRANT SELECT, INSERT ON notes TO authenticated;
CREATE TEMP TABLE owners AS SELECT n, CASE WHEN n = 0 THEN '%s'::uuid ELSE gen_random_uuid() END AS id FROM generate_series(0, 99) n;
INSERT INTO customers SELECT n * 10 + c, id, 'Customer ' || n * 10 + c FROM owners, generate_series(0, 9) c;
INSERT INTO orders SELECT o * 100 + n, id, n * 10 + o %% 10, (o %% 977) + 0.95, (ARRAY['new', 'paid', 'sent'])[o %% 3 + 1],
  now() - o * interval '7 minutes' FROM owners, generate_series(0, 999) o;
CREATE INDEX ON customers (owner);
CREATE INDEX ON orders (owner, created_at DESC);
CREATE INDEX ON orders (customer_id);
ANALYZE customers, orders;
NOTIFY pgrst, 'reload schema';
"""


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

    def busy(self):
        """The CPU time that everything on the machine has used, in seconds."""
        user, nice, system, _idle, _iowait, irq, softirq = map(int, self.run("head -n 1 /proc/stat").split()[1:8])
        return (user + nice + system + irq + softirq) / 100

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
        self.crowd = [one.EndUser(state, f"signin{i}@{one.drive.DOMAIN}") for i in range(one.CROWD)]
        self.passwords = [p.sign_in() for p in self.crowd]
        self.calls = AUTH

    def enter(self, way):
        self.token = self.person.fresh()

    def leave(self, way):
        pass

    def refresh_tokens(self, count):
        return self.person.refresh_tokens(count)

    def at(self, call):
        base = self.state["api_host"] + "/auth/v1"
        headers = {"apikey": self.state["ref"], "User-Agent": one.drive.BROWSER, "Content-Type": "application/json"}
        return address(base, None, call, headers, self.token)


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
        ids = [self.call("POST", f"{self.auth}/admin/users", {**p, "email_confirm": True}, admin)["id"] for p in self.passwords]
        self.machine.run("sudo docker exec -i supabase-db psql -XqAt -v ON_ERROR_STOP=1 -U postgres", TABLES % uuid.UUID(ids[0]))
        self.calls = AUTH + DATA
        self.enter("gateway")
        one.drive.wait("Supabase's Data API", self.has_orders, seconds=60, every=1)

    def healthy(self):
        try:
            return self.call("GET", f"{self.auth}/health", None, {"apikey": self.keys["ANON_KEY"]})
        except OSError:
            return False

    def has_orders(self):
        """The tables are served, and the user sees their own 20 newest, with their customers."""
        try:
            found = self.call("GET", self.rest + SELECTS["embed"], None, self.headers())
        except urllib.error.HTTPError:
            return False
        return len(found) == 20 and all(row["customers"]["name"].startswith("Customer ") for row in found)

    def call(self, method, url, body, headers):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json", **headers})
        with self.opener.open(req, timeout=30) as resp:
            return json.loads(resp.read())

    def headers(self):
        return {"apikey": self.keys["ANON_KEY"], "Authorization": f"Bearer {self.token}"}

    def others(self):
        names = self.machine.run("sudo docker ps --format '{{.Names}}'").split()
        return " ".join(sorted(set(names) - set(self.KEPT)))

    def enter(self, way):
        if way == "alone":
            self.machine.run(f"sudo docker pause {self.others()}")
        host = "http://10.9.1.2"
        self.auth = f"{host}:8000/auth/v1" if way == "gateway" else f"{host}:9999"
        self.rest = f"{host}:8000/rest/v1" if way == "gateway" else f"{host}:3000"
        if hasattr(self, "calls"):
            self.token = self.sign_in()["access_token"]

    def leave(self, way):
        if way == "alone":
            self.machine.run(f"sudo docker unpause {self.others()}")

    def sign_in(self):
        return self.call("POST", f"{self.auth}/token?grant_type=password", self.passwords[0], {"apikey": self.keys["ANON_KEY"]})

    def refresh_tokens(self, count):
        with one.concurrent.futures.ThreadPoolExecutor(4) as pool:
            return list(pool.map(lambda _: self.sign_in()["refresh_token"], range(count)))

    def at(self, call):
        return address(self.auth, self.rest, call, {"apikey": self.keys["ANON_KEY"], "Content-Type": "application/json"}, self.token)


def address(auth, rest, call, headers, token):
    """Where a call goes, and with which headers."""
    if call in ("refresh", "signin"):
        return f"{auth}/token?grant_type={'password' if call == 'signin' else 'refresh_token'}", headers
    headers = {**headers, "Authorization": f"Bearer {token}"}
    if call == "user":
        return f"{auth}/user", headers
    if call == "insert":
        return f"{rest}/notes", {**headers, "Prefer": "return=minimal"}
    return rest + SELECTS.get(call, "/orders?select=id,total,status&id=eq.4200"), headers


def measured(system, call, clients, seconds):
    extra = {}
    if call == "signin":
        extra["bodies"] = system.passwords
    elif call == "refresh":
        # Some to spare: wrk takes one to look at, and an answer that did not come brought none.
        extra["tokens"] = system.refresh_tokens(clients + clients // 5 + 10)
    elif call == "insert":
        extra["bodies"] = [{"body": f"A note of the measurement, number {i}"} for i in range(100)]
    url, headers = system.at(call)
    before = system.machine.busy()
    result = one.wrk(url, headers, clients, seconds, say=True, **extra)
    return {**result, "cpu_us": round((system.machine.busy() - before) / max(result["ok"], 1) * 1e6)}


def run(state_path, supabase, out_path):
    systems = [Oxarium(json.load(open(state_path))), Supabase(os.path.join(os.getcwd(), supabase))]
    for system in systems:
        system.machine.tell("stop")
    with open(out_path, "a", buffering=1) as out:
        for turn in range(ROUNDS):
            # Each round starts with the other one.
            for system in systems[turn % 2:] + systems[:turn % 2]:
                name = type(system).__name__
                system.machine.tell("cont")
                time.sleep(10)
                for way in system.ways:
                    system.enter(way)
                    for call in system.calls:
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
    found = {}
    for x in lines:
        found.setdefault((x["call"], x["clients"], x["way"]), []).append(x)

    def of(call, clients, way, key):
        runs = found.get((call, clients, way), [])
        return statistics.median(x["ok"] / x["seconds"] if key == "rate" else x[key] for x in runs) if runs else None

    def cell(call, clients, way):
        rate = of(call, clients, way, "rate")
        if rate is None:
            return " | ".join(["-"] * 4)
        p50, p99, cpu = (of(call, clients, way, key) for key in ("p50_ms", "p99_ms", "cpu_us"))
        return f"{rate:,.0f} | {p50:.1f} | {p99:.1f} | {cpu:,.0f}"

    ways = {"edge": "Oxarium", "gateway": "Supabase", "alone": "Supabase, straight at the service"}
    print(f"### The same calls, answered by Oxarium and by self-hosted Supabase\n\nMedian of {max((x['round'] for x in lines), default=0)} rounds. "
          "Answers per second, latency in ms, CPU time of the whole machine per answer in µs.\n")
    print("| Call | Clients | " + " | ".join(f"{name}: per s | p50 | p99 | CPU" for name in ways.values()) + " |")
    print("| --- | ---: |" + " ---: |" * 12)
    rows = {((AUTH + DATA).index(x["call"]), x["call"], x["clients"]) for x in lines}
    for _, call, clients in sorted(rows):
        print(f"| {call} | {clients} | " + " | ".join(cell(call, clients, way) for way in ways) + " |")
    wrong = [f"{x['system']} {x['way']} {x['call']} {x['clients']}: refused {x['refused']}, broken {x['broken']}"
             for x in lines if x["refused"] or x["broken"]]
    print("\nRefused or broken: " + ("; ".join(wrong) if wrong else "none") + ".")


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "run":
        run(*sys.argv[2:])
    elif len(sys.argv) == 3 and sys.argv[1] == "report":
        report(sys.argv[2])
    else:
        raise SystemExit(__doc__)
