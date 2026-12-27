#!/usr/bin/env python3
"""Sets up the measured site and drives its traffic, from the runner, through the machine's HTTPS
edge only (with the installer's own CA; nothing is fetched without checking the certificate).

  drive.py setup STATE.json      the admin signs in (with TOTP, as the API requires before it
                                 creates anything), one project with a database and a web app
                                 that reads it, analytics on, an API token for the token calls
  drive.py check STATE.json      each page of the site once, before anything is measured: a site
                                 that does not reach its database measures nothing; and a call of
                                 the site's server side to its own project's API, whose public name
                                 leads back to the same machine
  drive.py quiet STATE.json SECONDS PHASES.jsonl
  drive.py normal STATE.json SECONDS PHASES.jsonl
                                 35 requests a minute at random moments: page views that read the
                                 database and send their analytics event, an end-user sign-in every
                                 two minutes (an emailed code; the machine writes mail to files,
                                 MAIL_DIR, and the code is read from there over ssh), an API call
                                 with the token now and then
  drive.py load STATE.json SECONDS PHASES.jsonl
                                 four clients in a loop, each waiting for its answer: the console's
                                 public settings, an API call with the token, the app through the
                                 edge, and a page of the app that opens a new database connection
                                 for each request (through the Postgres router, which is not
                                 reachable from outside the machine)
                                 Every phase also records each request that failed, with its times and
                                 its error, and what the machine's kernel and its edge had counted before
                                 and after it (pss.py --net). How the connections stand while a request
                                 waits too long is written to stuck/ beside PHASES.jsonl.
  drive.py wake STATE.json VISITS PHASES.jsonl
                                 the app and its database sleep after a minute; each visit comes
                                 when both are asleep, in turn to a page that needs the app only
                                 and to one that needs the database too
  drive.py visitor STATE.json    once, unmeasured (for the profile of which functions run): what a
                                 visitor waits for and a normal day does not do every minute: an
                                 end user signs up and in with a password, refreshes the session,
                                 reads and leaves it; the admin signs in, opens the console, leaves
  drive.py backup STATE.json SINCE
                                 as a user sees it after a restart of the machine: the owner asks
                                 for a full backup of the site's database, which must be listed with
                                 an end after SINCE (epoch seconds) within 120 s; prints the result
  drive.py data-api STATE.json on|off
                                 for supabase.mjs: the owner switches the project's Data API; `on` ends
                                 when the console says so of production, with a table of tasks for
                                 signed-in people (row level security, own rows only) and a function
  drive.py asleep STATE.json     for supabase.mjs: the app and its database sleep after a minute from
                                 here on; ends when they do
  drive.py passkeys STATE.json   for hosted.mjs: the owner allows passkeys on the sign-in pages; prints `on`,
                                 or why the server has none
  drive.py code ADDRESS SINCE    for supabase.mjs and hosted.mjs: the code of the newest mail to ADDRESS written
                                 after SINCE (epoch milliseconds), or nothing
  drive.py not-me ADDRESS        for hosted.mjs: the link of the button "That was not me" in the first mail to
                                 ADDRESS that has one, or nothing

env: DOMAIN, CONSOLE (the console's host; console.DOMAIN unless set), ADMIN_EMAIL, ADMIN_PASSWORD_FILE, CA (the installer's ca.pem), APP_IMAGE
(the web app as 10.0.2.2:5000/...@sha256:...), SSH_KEY (the machine's throwaway key), MAIL_DIR
(on the machine), CONTAINERD_IDLE_STOP (seconds, 0 = off), EDGE (the one address at which the runner
reaches the machine's names; unless set, PUBLIC_ADDRESS or else 127.0.0.1, the forwarded ports).
STATE.json holds the run's secrets (the token, the TOTP secret); it stays on
the runner and is not part of the artifact. Neither secrets, codes nor tokens are printed (but for
`code` and `not-me`, whose caller keeps it to itself).
"""
import base64
import contextlib
import datetime
import hashlib
import hmac
import http.client
import http.cookiejar
import json
import os
import random
import re
import shlex
import subprocess
import ssl
import struct
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

DOMAIN = os.environ.get("DOMAIN", "")
CONSOLE = f"https://{os.environ.get('CONSOLE') or f'console.{DOMAIN}'}"
# A visitor's browser. HTTP libraries are counted as bots by the edge's analytics and dropped.
BROWSER = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"


def tls():
    return ssl.create_default_context(cafile=os.environ["CA"])


class Refused(RuntimeError):
    """An answer that was not expected. `again`: after how many seconds the console wants to be asked again, if it says so."""

    def __init__(self, said, status, again=None):
        super().__init__(said)
        self.status, self.again = status, int(again) if again and again.isdigit() else None


class Client:
    """JSON over HTTPS with a cookie jar (the admin's session) or a bearer token."""

    def __init__(self, token=None):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=tls()), urllib.request.HTTPCookieProcessor(self.jar)
        )
        self.token = token

    def call(self, method, path, body=None, expect=(200, 201, 202, 204)):
        url = path if path.startswith("https://") else CONSOLE + path
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        else:
            # Cookie requests that change something name the console as their origin (CSRF).
            req.add_header("Origin", CONSOLE)
        again = None
        try:
            with self.opener.open(req, timeout=60) as resp:
                status, raw = resp.status, resp.read()
        except urllib.error.HTTPError as error:
            status, raw, again = error.code, error.read(), error.headers.get("Retry-After")
        if status not in expect:
            raise Refused(f"{method} {path}: {status} {raw[:2000]!r}", status, again)
        return json.loads(raw) if raw else None


def totp(secret_b32, at=None):
    """RFC 6238: SHA-1, 6 digits, 30-second steps."""
    key = base64.b32decode(secret_b32.upper() + "=" * (-len(secret_b32) % 8))
    counter = int((at or time.time()) // 30)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def wait(what, check, seconds=600, every=3):
    deadline = time.time() + seconds
    while time.time() < deadline:
        result = check()
        if result:
            return result
        time.sleep(every)
    raise RuntimeError(f"{what}: not ready after {seconds} s")


def sign_in(email, password, secret=None):
    c = Client()
    r = c.call("POST", "/v1/auth/login", {"email": email, "password": password})
    if r["status"] == "mfa_required":
        # A code from a step not used before: the one just used may be refused as a replay.
        time.sleep(30 - time.time() % 30 + 1)
        c.call("POST", "/v1/auth/login/mfa", {"mfa_ticket": r["mfa_ticket"], "code": totp(secret)})
    return c


def make_site(owner, workspace, name):
    """A project with a database and the site's app, deployed; returns when both are ready."""
    project = owner.call("POST", f"/v1/workspaces/{workspace}/projects", {"name": name})
    envs = owner.call("GET", f"/v1/projects/{project['id']}/environments")["data"]
    env = next(e for e in envs if e["kind"] == "production")
    owner.call("POST", f"/v1/environments/{env['id']}/database")
    database = wait(
        "database",
        lambda: (lambda d: d if d["status"] == "ready" else None)(
            owner.call("GET", f"/v1/environments/{env['id']}/database")
        ),
    )

    here = os.path.dirname(os.path.abspath(__file__))
    migration = open(os.path.join(here, "site", "0001_site.sql")).read()
    deployment = owner.call(
        "POST",
        f"/v1/environments/{env['id']}/deployments",
        {
            "source": {
                "type": "images",
                "images": {"web": os.environ["APP_IMAGE"]},
                # A project has no service until its file names one.
                "config": '[services.web]\nkind = "web"\nport = 8080\n',
                "migrations": [{"name": "0001_site.sql", "sql": migration}],
            }
        },
    )

    def live():
        d = owner.call("GET", f"/v1/deployments/{deployment['id']}")
        if d["status"] in ("failed", "canceled", "superseded"):
            raise RuntimeError(f"deployment {d['status']}: {d.get('status_message')} {d.get('status_detail')}")
        return d if d["status"] == "ready" else None

    wait("deployment", live, seconds=900)
    return project, env, database


# End-user sign-in for the workspace's apps: open sign-up, an emailed code; the comparisons (speed.py) also
# sign in with a password.
SIGN_IN = {"enabled": True, "signup": "open", "methods": {"email_code": True, "password": True}}


def setup(state_path):
    email = os.environ["ADMIN_EMAIL"]
    password = open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip()
    # The API creates nothing for an account without a second factor.
    if os.path.exists("totp-secret"):  # turned on in the browser already (console.sh)
        secret = open("totp-secret").read().strip()
    else:
        owner = sign_in(email, password)
        enrol = owner.call("POST", "/v1/me/mfa/totp")
        secret = enrol["secret"]
        owner.call("POST", "/v1/me/mfa/totp/enable", {"code": totp(secret)})
    owner = sign_in(email, password, secret)
    me = owner.call("GET", "/v1/me")
    workspace = me["workspaces"][0]["id"]

    project, env, database = make_site(owner, workspace, "Site")
    owner.call("PATCH", f"/v1/projects/{project['id']}/analytics/settings", {"enabled": True})
    owner.call("PUT", f"/v1/workspaces/{workspace}/auth", SIGN_IN)
    wait(
        "sign-in",
        lambda: owner.call("GET", f"/v1/workspaces/{workspace}/auth")["state"] == "ready",
        seconds=600,
    )
    token = owner.call(
        "POST",
        f"/v1/workspaces/{workspace}/tokens",
        {"name": "one-server", "scopes": ["projects:read"], "expires_in_days": 1},
    )["token"]
    state = {
        "workspace": workspace,
        "project": project["id"],
        "ref": project["ref"],
        "environment": env["id"],
        "database": database["id"],
        "app": f"https://web-{project['ref']}.apps.{DOMAIN}",
        "token": token,
        "totp_secret": secret,
        "api_host": f"https://{project['ref']}.apps.{DOMAIN}",
        # Sign-ins take turns among four visitors: the control plane sends one code per address a
        # minute and five an hour. The first visit of each is a sign-up, the others return.
        "visitors": [f"visitor{i}@{DOMAIN}" for i in range(1, 5)],
    }
    fd = os.open(state_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(state, f)
    print(f"site ready: {state['app']}")


# ---------------------------------------------------------------- traffic


class Tally:
    def __init__(self):
        self.lock = threading.Lock()
        self.by_kind = {}
        self.failures = []  # each request that failed: what, when it began, the seconds it took, the error
        self.waiting = {}  # those without their answer: what, and when it began

    def begin(self, kind):
        """A request goes out; what `end` wants of it."""
        ticket = object()
        with self.lock:
            self.waiting[ticket] = (kind, time.time())
        return ticket

    def end(self, ticket, seconds, error=None):
        """Counts one request, and keeps one that failed."""
        with self.lock:
            if ticket not in self.waiting:
                return  # it was given up at the end of its phase
            kind, began = self.waiting.pop(ticket)
            k = self.by_kind.setdefault(kind, {"ok": 0, "failed": 0, "seconds": []})
            k["failed" if error else "ok"] += 1
            k["seconds"].append(round(seconds, 4))
            if error:
                self.failures.append({"what": kind, "began": began, "seconds": round(seconds, 3), "error": error})

    def summary(self):
        out = {}
        for kind, k in self.by_kind.items():
            s = sorted(k["seconds"]) or [0]
            out[kind] = {
                "ok": k["ok"],
                "failed": k["failed"],
                "p50_ms": round(s[len(s) // 2] * 1000, 1),
                "p95_ms": round(s[min(len(s) - 1, int(len(s) * 0.95))] * 1000, 1),
                "max_ms": round(s[-1] * 1000, 1),
            }
        return out


def timed(tally, kind, fn):
    """Calls `fn` and counts it, with the seconds it took, or those that it returns. Whether it went well."""
    ticket, start = tally.begin(kind), time.monotonic()
    try:
        own = fn()
        tally.end(ticket, own if isinstance(own, float) else time.monotonic() - start)
        return True
    except Exception as error:  # noqa: BLE001 - counted, the phase goes on
        name = "" if isinstance(error, RuntimeError) else f"{type(error).__name__}: "
        said = " ".join(f"{name}{error}".split())
        tally.end(ticket, time.monotonic() - start, said)
        print(f"{clock(time.time())} {kind} failed: {said}", file=sys.stderr)
        return False


def clock(t):
    """The runner's time of day, UTC."""
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%H:%M:%S.%f")[:-3]


STUCK_S = 5  # a request that waits longer for its answer is looked at, and once more after four times that
SOCKETS = ["ss", "-tanpoi", "state", "connected", "exclude", "time-wait"]
EDGE = os.environ.get("EDGE") or os.environ.get("PUBLIC_ADDRESS") or "127.0.0.1"


def look(folder, phase, kind, began):
    """How the connections stand while a request waits: which leg of its way it hangs on."""
    now = time.time()
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, f"{phase}-{clock(began)[:8].replace(':', '')}-{kind}-{now - began:.0f}s.txt"), "w") as f:
        f.write(f"{kind}, asked at {clock(began)}, without its answer at {clock(now)}\n\n== the machine\n")
        f.write(on_machine(*SOCKETS) + "\n\n== the runner\n")
        f.write(subprocess.run([*SOCKETS, "dst", EDGE], capture_output=True, text=True, timeout=30).stdout)


def watch(tally, phase, folder, over):
    """Looks at requests that hang, until the phase is over: twice at each, at ten of a phase at the most."""
    looks = {}
    while not over.wait(1):
        with tally.lock:
            waiting = list(tally.waiting.items())
        for ticket, (kind, began) in waiting:
            done = looks.get(ticket, 0)
            if done == 2 or time.time() - began < STUCK_S * 4**done or (not done and len(looks) == 10):
                continue
            looks[ticket] = done + 1
            try:
                look(folder, phase, kind, began)
            except (OSError, subprocess.SubprocessError) as error:
                print(f"no look at a {kind} that hangs: {error}", file=sys.stderr)


def counted():
    """What the machine's kernel and its edge have counted so far; None when the machine did not say."""
    try:
        return json.loads(on_machine("python3", "-I", "-B", "/root/one-server/pss.py", "--net"))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"the machine's counters were not read: {error}", file=sys.stderr)
        return None


@contextlib.contextmanager
def measured(name, phases_path, more=None):
    """One phase: its requests, what the machine counted before and after them, and its line in PHASES.jsonl.
    `more` is read at its end."""
    tally, over, before = Tally(), threading.Event(), counted()
    folder = os.path.join(os.path.dirname(os.path.abspath(phases_path)), "stuck")
    watcher = threading.Thread(target=watch, args=(tally, name, folder, over), daemon=True)
    watcher.start()
    start = time.time()
    try:
        yield tally, start
    finally:
        end = time.time()
        over.set()
        watcher.join(timeout=60)
        for ticket, (_, began) in list(tally.waiting.items()):
            tally.end(ticket, end - began, "still without its answer when the phase was over")
        line = {"phase": name, "start": start, "end": end, "requests": tally.summary(), "failures": tally.failures,
                "machine": {"before": before, "after": counted()}, **(more or {})}
        with open(phases_path, "a") as f:
            f.write(json.dumps(line) + "\n")


@contextlib.contextmanager
def asking(path):
    """A request that went wrong says which one it was: with the answer it got, or that it got none."""
    try:
        yield
    except urllib.error.HTTPError as error:
        # The site answers with its reason, the edge with its own.
        said = " ".join(error.read(2000).decode("utf-8", "replace").split())
        raise RuntimeError(f"{path} {error.code}: {said[:400]}") from None
    except (OSError, http.client.HTTPException) as error:
        raise RuntimeError(f"{path} got no answer: {type(error).__name__}: {error}") from error


def visit(state, opener, path):
    req = urllib.request.Request(state["app"] + path, headers={"User-Agent": BROWSER})
    with asking(path), opener.open(req, timeout=60) as resp:
        if resp.status != 200:
            raise RuntimeError(f"page {resp.status}")
        resp.read()


def page_view(state, opener):
    visit(state, opener, "/")
    beacon = urllib.request.Request(
        state["app"] + "/_oxarium/e",
        data=json.dumps({"name": "pageview", "path": "/"}).encode(),
        method="POST",
        headers={"User-Agent": BROWSER, "Origin": state["app"], "Content-Type": "text/plain"},
    )
    with asking("/_oxarium/e"), opener.open(beacon, timeout=30) as resp:
        if resp.status != 202:
            raise RuntimeError(f"beacon {resp.status}")


# Runs on the machine as root: what a pattern finds in the newest mail to an address written after a moment, or in the
# first one that has it.
READ_MAIL = """
import email, os, re, sys
folder, address, after = sys.argv[1], sys.argv[2].lower(), int(sys.argv[3])
newest, pattern = sys.argv[4] == "newest", sys.argv[5]
for name in sorted(os.listdir(folder), reverse=newest):
    if not name.endswith(".eml") or int(name.split("-")[0]) <= after:
        continue
    with open(os.path.join(folder, name), "rb") as f:
        mail = email.message_from_bytes(f.read())
    if address not in (mail.get("To") or "").lower():
        continue
    text = "".join(
        (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
        for part in mail.walk()
        if part.get_content_type() == "text/plain"
    )
    found = re.search(pattern, text)
    if found or newest:
        print(found.group(1) if found else "")
        break
"""


def on_machine(*command, timeout=30):
    """What a command prints, run on the machine as root."""
    return subprocess.run(
        ["ssh", "-i", os.environ["SSH_KEY"], "-p", "2222", "-o", "StrictHostKeyChecking=no",
         "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", "debian@127.0.0.1",
         # ssh hands its arguments to the remote shell: each is quoted for it.
         "sudo", *(shlex.quote(word) for word in command)],
        capture_output=True, text=True, timeout=timeout,
    ).stdout.strip()


def mailed_since():
    """The moment from which a mail counts as new. The machine names its mails by its own clock, which
    may be some milliseconds behind this one; one address gets at most one mail a minute, so five
    seconds of slack never find an older code."""
    return int(time.time() * 1000) - 5000


def newest_code(address, after_ms):
    """The sign-in code mailed to `address` after `after_ms`, read over SSH (never printed)."""
    out = from_mail(address, after_ms, "newest", r"\b(\d{6})\b")
    return out if re.fullmatch(r"\d{6}", out) else None


def from_mail(address, after_ms, which, pattern):
    return on_machine(
        "python3", "-I", "-B", "-c", READ_MAIL, os.environ["MAIL_DIR"], address, str(after_ms), which, pattern
    )


def end_user_sign_in(state, opener, email):
    """An end user signs in with an emailed code through the project's API host. The session, and the
    seconds the two calls took: how the code gets from the machine to here is no part of a sign-in."""
    took = 0.0

    def post(path, body):
        nonlocal took
        req = urllib.request.Request(
            state["api_host"] + path,
            data=json.dumps(body).encode(),
            method="POST",
            headers={"apikey": state["ref"], "Content-Type": "application/json", "User-Agent": BROWSER},
        )
        start = time.monotonic()
        with opener.open(req, timeout=30) as resp:
            answer = resp.read()
        took += time.monotonic() - start
        return json.loads(answer or b"{}")

    asked = mailed_since()
    post("/auth/v1/otp", {"email": email, "create_user": True})
    code = wait("sign-in code", lambda: newest_code(email, asked), seconds=60, every=1)
    session = post("/auth/v1/verify", {"email": email, "token": code, "type": "email"})
    if not session.get("access_token"):
        raise RuntimeError("no session")
    return session, took


def api_call(state):
    Client(state["token"]).call("GET", f"/v1/projects/{state['project']}")


def meta():
    Client().call("GET", "/v1/meta")


# The page of a first visit, and what has to wake for it.
FIRST_VISITS = [("wake_app", "/plain"), ("wake_app_and_database", "/")]


def check(state_path):
    """Every page of the site must answer before anything is measured. The first answers are
    printed: a page that only works later is a finding too."""
    state = json.load(open(state_path))
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=tls()))
    own_address = re.search(r" src ([0-9.]+)", on_machine("ip", "-4", "route", "get", "10.0.2.2"))
    if not own_address:
        sys.exit("the machine's own address is not known")
    api = urllib.parse.urlencode({"host": state["api_host"].removeprefix("https://"), "address": own_address[1]})
    for path in ("/plain", "/", "/new", f"/own-api?{api}"):
        began, said = time.monotonic(), None
        while True:
            try:
                visit(state, opener, path)
                break
            except Exception as error:  # noqa: BLE001 - shown, tried again for half a minute
                if str(error) != said:
                    said = str(error)
                    print(f"check of the site: {said}", file=sys.stderr)
                if time.monotonic() - began > 30:
                    sys.exit(f"the site's page {path} does not work")
                time.sleep(1)
        print(f"{path} answers" + (f" after {time.monotonic() - began:.0f} s" if said else ""))


def wake(state_path, visits, phases_path):
    """Times first visits: each one comes when the app and its database are asleep and, with the
    idle stop on, containerd is stopped. What fails is recorded, so the memory report still comes."""
    more = {"visits": [], "asked": visits, "error": None}
    with measured("wake", phases_path, more) as (tally, _):
        try:
            first_visits(json.load(open(state_path)), visits, tally, more["visits"])
        except Exception as failure:  # noqa: BLE001 - recorded, and the run ends red after its report
            more["error"] = str(failure)
            print(f"wake failed: {failure}", file=sys.stderr)
    print(json.dumps({"phase": "wake", "visits": more["visits"]}))


def first_visits(state, visits, tally, seen):
    password = open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip()
    idle_stop = int(os.environ.get("CONTAINERD_IDLE_STOP") or 0)
    environment = f"/v1/environments/{state['environment']}"
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=tls()))

    def containerd_stopped():
        return on_machine("systemctl", "is-active", "containerd") == "inactive"

    owner = sign_in(os.environ["ADMIN_EMAIL"], password, state["totp_secret"])
    services = owner.call("GET", f"{environment}/services")["data"]
    web = f"{environment}/services/" + next(s["service_id"] for s in services if s["service_name"] == "web")
    owner.call("PATCH", web, {"sleep_after_s": 60})
    owner.call("PATCH", f"/v1/admin/databases/{state['database']}", {"sleep_after_s": 60})

    def asleep():
        return all(owner.call("GET", path)["status"] == "sleeping" for path in (web, f"{environment}/database"))

    for turn in range(visits):
        kind, path = FIRST_VISITS[turn % len(FIRST_VISITS)]
        wait("sleep of the app and its database", asleep, seconds=600, every=5)
        if idle_stop:
            wait("containerd's idle stop", containerd_stopped, seconds=idle_stop + 300, every=5)
        stopped = containerd_stopped()
        began = time.monotonic()
        timed(tally, kind, lambda path=path: visit(state, opener, path))
        seen.append({"kind": kind, "seconds": round(time.monotonic() - began, 3), "containerd_stopped": stopped})
        # The API hears of the wake a moment later. Until then it still says `sleeping`, and the
        # next visit would find everything awake.
        wait("the wake in the API", lambda: owner.call("GET", web)["status"] != "sleeping", seconds=60, every=1)


def phase(kind, state_path, seconds, phases_path):
    state = json.load(open(state_path))
    with measured(kind, phases_path) as (tally, start):
        if kind == "quiet":
            time.sleep(seconds)
        else:
            {"normal": normal, "load": load}[kind](state, tally, start, seconds)
    print(json.dumps({"phase": kind, "requests": tally.summary()}))


def normal(state, tally, start, seconds):
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=tls()))
    # 35 a minute at random moments: an end-user sign-in every two minutes, an API call with
    # the token about once a minute and a half, page views for the rest.
    n = round(35 * seconds / 60)
    sign_ins = [120.0 * i + random.uniform(0, 10) for i in range(int(seconds // 120))]
    api_calls = max(1, round(seconds / 90))
    others = sorted(random.uniform(0, seconds) for _ in range(n - len(sign_ins)))
    kinds = ["page"] * (len(others) - api_calls) + ["api"] * api_calls
    random.shuffle(kinds)
    plan = sorted([(at, "sign_in") for at in sign_ins] + list(zip(others, kinds)))
    work = {
        "page": ("page_view", lambda: page_view(state, opener)),
        "api": ("api_call", lambda: api_call(state)),
    }
    turn, running = 0, []
    for at, what in plan:
        time.sleep(max(0.0, start + at - time.time()))
        if what == "sign_in":
            email = state["visitors"][turn % len(state["visitors"])]
            turn += 1
            name, fn = "end_user_sign_in", lambda email=email: end_user_sign_in(state, opener, email)[1]
        else:
            name, fn = work[what]
        thread = threading.Thread(target=timed, args=(tally, name, fn))
        thread.start()
        running.append(thread)
    time.sleep(max(0.0, start + seconds - time.time()))
    # Every request is counted, also one still waiting for its answer or its code.
    for thread in running:
        thread.join(timeout=120)


def load(state, tally, start, seconds):
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=tls()))
    clients = {
        "meta": meta,
        "api_call": lambda: api_call(state),
        "page_view": lambda: page_view(state, opener),
        "new_connection": lambda: visit(state, opener, "/new"),
    }

    def loop(kind, fn):
        while time.time() < start + seconds:
            if not timed(tally, kind, fn):
                time.sleep(1)  # a server that is gone answers at once: not a hundred thousand failures

    threads = [threading.Thread(target=loop, args=item) for item in clients.items()]
    for t in threads:
        t.start()
    for t in threads:
        t.join()


def visitor(state_path):
    """An end user with a password, and the admin in the console, once each. Nothing is measured;
    the password is made here and never written or printed."""
    state = json.load(open(state_path))
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=tls()))

    def auth(path, body=None, bearer=None, method="POST"):
        req = urllib.request.Request(
            state["api_host"] + path,
            data=None if body is None else json.dumps(body).encode(),
            method=method,
            headers={"apikey": state["ref"], "Content-Type": "application/json", "User-Agent": BROWSER},
        )
        if bearer:
            req.add_header("Authorization", f"Bearer {bearer}")
        with opener.open(req, timeout=30) as resp:
            return json.loads(resp.read() or b"{}")

    done, failed = [], []

    def step(name, fn):
        # Each step on its own: one that fails leaves the rest of the profile.
        try:
            fn()
            done.append(name)
        except Exception as error:  # noqa: BLE001 - reported below
            failed.append(f"{name}: " + (f"HTTP {error.code}" if hasattr(error, "code") else f"{error}"[:300]))

    step("end user with a password", lambda: end_user_with_password(auth))
    step("the Data API switched on", lambda: data_api(state_path, True))
    step("end user with rows", lambda: end_user_with_rows(auth))
    step("admin in the console", lambda: admin_in_console(state))
    owner = owner_of(state)
    services = owner.call("GET", f"/v1/environments/{state['environment']}/services")["data"]
    ids = {**state, "web": next(s["service_id"] for s in services if s["service_name"] == "web")}
    for page in CONSOLE_PAGES:
        step(page, lambda page=page: owner.call("GET", page.format(**ids)))
    print(json.dumps({"phase": "visitor", "done": done, "failed": failed}))
    for line in failed:
        print(f"::warning::visitor step failed: {line}")


def end_user_with_password(auth):
    import secrets

    email, password = f"password-visitor@{DOMAIN}", secrets.token_urlsafe(24)
    asked = mailed_since()
    signed_up = auth("/auth/v1/signup", {"email": email, "password": password})
    if not signed_up.get("access_token"):
        # Confirmations on: the code of the mail confirms the address.
        code = wait("sign-up code", lambda: newest_code(email, asked), seconds=60, every=1)
        auth("/auth/v1/verify", {"email": email, "token": code, "type": "signup"})
    session = auth("/auth/v1/token?grant_type=password", {"email": email, "password": password})
    session = auth("/auth/v1/token?grant_type=refresh_token", {"refresh_token": session["refresh_token"]})
    auth("/auth/v1/user", bearer=session["access_token"], method="GET")
    auth("/auth/v1/logout", {}, bearer=session["access_token"])


def end_user_with_rows(auth):
    """Someone who is signed in writes and reads a row over the Data API, and signs in again: with a new
    password, and with a code by mail."""
    import secrets

    email, password = f"rows-visitor@{DOMAIN}", secrets.token_urlsafe(24)
    asked = mailed_since()
    signed_up = auth("/auth/v1/signup", {"email": email, "password": password})
    if not signed_up.get("access_token"):
        code = wait("sign-up code", lambda: newest_code(email, asked), seconds=60, every=1)
        signed_up = auth("/auth/v1/verify", {"email": email, "token": code, "type": "signup"})
    token = signed_up["access_token"]

    # "On" is the database's; the Data API's own process starts with the first project that has it on.
    def written():
        try:
            auth("/rest/v1/tasks", {"title": "a row"}, bearer=token)
            return True
        except urllib.error.HTTPError as error:
            if error.code != 503:
                raise
            return False

    wait("the Data API's first answer", written, seconds=60, every=1)
    auth("/rest/v1/tasks?select=title", bearer=token, method="GET")
    password = secrets.token_urlsafe(24)
    auth("/auth/v1/user", {"password": password, "data": {"name": "Rows"}}, bearer=token, method="PUT")
    auth("/auth/v1/logout?scope=global", {}, bearer=token)
    auth("/auth/v1/settings", method="GET")
    session = auth("/auth/v1/token?grant_type=password", {"email": email, "password": password})
    auth("/auth/v1/logout", {}, bearer=session["access_token"])
    time.sleep(60)  # one mail a minute to an address
    asked = mailed_since()
    auth("/auth/v1/otp", {"email": email})
    code = wait("code by mail", lambda: newest_code(email, asked), seconds=60, every=1)
    auth("/auth/v1/verify", {"email": email, "token": code, "type": "email"})


# What the console asks for when its pages open; the names in braces are the site's.
CONSOLE_PAGES = (
    "/v1/me", "/v1/me/sessions", "/v1/workspaces", "/v1/status", "/v1/compute/sizes",
    *(f"/v1/projects/{{project}}{page}" for page in (
        "", "/summary", "/services", "/databases", "/auth", "/users", "/attributes", "/data-api",
        "/data-api/objects?environment_id={environment}", "/data-api/advice?environment_id={environment}",
        "/billing", "/products", "/payments", "/subscriptions", "/registry-credentials")),
    *(f"/v1/environments/{{environment}}{page}" for page in ("/services", "/domains", "/variables", "/logs", "/webhooks")),
    *(f"/v1/databases/{{database}}{page}" for page in (
        "", "/backups", "/metrics", "/schema", "/sessions", "/migrations", "/extensions")),
    "/v1/services/{web}/metrics?environment_id={environment}", "/v1/instance/settings", "/v1/instance/backups",
    *(f"/v1/admin/{page}" for page in ("overview", "nodes", "databases", "workloads", "audit")),
)


def admin_in_console(state):
    admin_password = open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip()
    owner = sign_in(os.environ["ADMIN_EMAIL"], admin_password, state["totp_secret"])
    with owner.opener.open(urllib.request.Request(CONSOLE + "/", headers={"User-Agent": BROWSER}), timeout=30) as r:
        r.read()
    owner.call("GET", "/v1/me")
    owner.call("GET", f"/v1/projects/{state['project']}")
    owner.call("GET", f"/v1/environments/{state['environment']}/services")
    owner.call("POST", "/v1/auth/logout")


def backup(state_path, since):
    state = json.load(open(state_path))
    password = open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip()
    owner = sign_in(os.environ["ADMIN_EMAIL"], password, state["totp_secret"])
    path = f"/v1/databases/{state['database']}/backups"
    start = time.time()

    def asked():
        # 409: a backup is running already, or the database is still waking; ask again.
        return owner.call("POST", path, {}, expect=(202, 204, 409)) is None

    def listed():
        for b in owner.call("GET", path)["data"]:
            if datetime.datetime.fromisoformat(b["finished_at"].replace("Z", "+00:00")).timestamp() > since:
                return b
        return None

    try:
        wait("backup asked", asked, seconds=120, every=5)
        b = wait("backup listed", listed, seconds=max(1, 120 - (time.time() - start)), every=5)
        print(json.dumps({"ok": True, "seconds": round(time.time() - start), "backup": b["name"],
                          "finished_at": b["finished_at"], "size_bytes": b["size_bytes"]}))
    except RuntimeError as error:
        print(json.dumps({"ok": False, "seconds": round(time.time() - start), "error": str(error)}))
        sys.exit(1)


def owner_of(state):
    return sign_in(os.environ["ADMIN_EMAIL"], open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip(), state["totp_secret"])


# As a migration writes them. `notes` of the site stays as it is: without row level security.
TASKS = (
    """CREATE TABLE tasks (
         id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
         owner uuid NOT NULL DEFAULT auth.uid(),
         title text NOT NULL,
         done boolean NOT NULL DEFAULT false,
         UNIQUE (owner, title))""",
    "ALTER TABLE tasks ENABLE ROW LEVEL SECURITY",
    """CREATE POLICY own_rows ON tasks TO authenticated
         USING (owner = (SELECT auth.uid())) WITH CHECK (owner = (SELECT auth.uid()))""",
    "CREATE FUNCTION open_tasks() RETURNS bigint LANGUAGE sql STABLE AS 'SELECT count(*) FROM public.tasks WHERE NOT done'",
    "GRANT EXECUTE ON FUNCTION open_tasks() TO authenticated",
)


def data_api_on(owner, state):
    """Switches the project's Data API on; the seconds until production's database has it."""
    setting = f"/v1/projects/{state['project']}/data-api"
    began = time.monotonic()
    owner.call("PATCH", setting, {"enabled": True, "server_bypasses_rls": True})

    def ready():
        environments = owner.call("GET", setting)["environments"]
        return next(e for e in environments if e["kind"] == "production")["state"] == "on"

    wait("the Data API in the database", ready, seconds=180, every=1)
    return round(time.monotonic() - began, 1)


def data_api(state_path, on):
    state = json.load(open(state_path))
    owner = owner_of(state)
    if not on:
        owner.call("PATCH", f"/v1/projects/{state['project']}/data-api", {"enabled": False})
        return
    print(json.dumps({"on_after_s": data_api_on(owner, state)}))
    for sql in TASKS:
        owner.call("POST", f"/v1/databases/{state['database']}/query", {"sql": sql, "read_only": False})


def asleep(state_path):
    state = json.load(open(state_path))
    owner = owner_of(state)
    environment = f"/v1/environments/{state['environment']}"
    services = owner.call("GET", f"{environment}/services")["data"]
    web = f"{environment}/services/" + next(s["service_id"] for s in services if s["service_name"] == "web")
    owner.call("PATCH", web, {"sleep_after_s": 60})
    owner.call("PATCH", f"/v1/admin/databases/{state['database']}", {"sleep_after_s": 60})
    wait(
        "sleep of the app and its database",
        lambda: all(owner.call("GET", path)["status"] == "sleeping" for path in (web, f"{environment}/database")),
        seconds=400,
    )


def passkeys(state_path):
    state = json.load(open(state_path))
    auth = {**SIGN_IN, "methods": {**SIGN_IN["methods"], "passkey": True}}
    said = owner_of(state).call("PUT", f"/v1/workspaces/{state['workspace']}/auth", auth, expect=(200, 422))
    print(" ".join(error["code"] for error in said.get("errors", [])) or "on")


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "setup":
        setup(sys.argv[2])
    elif len(sys.argv) == 3 and sys.argv[1] == "check":
        check(sys.argv[2])
    elif len(sys.argv) == 5 and sys.argv[1] in ("quiet", "normal", "load"):
        phase(sys.argv[1], sys.argv[2], float(sys.argv[3]), sys.argv[4])
    elif len(sys.argv) == 5 and sys.argv[1] == "wake":
        wake(sys.argv[2], int(sys.argv[3]), sys.argv[4])
    elif len(sys.argv) == 3 and sys.argv[1] == "visitor":
        visitor(sys.argv[2])
    elif len(sys.argv) == 4 and sys.argv[1] == "backup":
        backup(sys.argv[2], int(sys.argv[3]))
    elif len(sys.argv) == 4 and sys.argv[1] == "data-api" and sys.argv[3] in ("on", "off"):
        data_api(sys.argv[2], sys.argv[3] == "on")
    elif len(sys.argv) == 3 and sys.argv[1] == "asleep":
        asleep(sys.argv[2])
    elif len(sys.argv) == 3 and sys.argv[1] == "passkeys":
        passkeys(sys.argv[2])
    elif len(sys.argv) == 4 and sys.argv[1] == "code":
        print(newest_code(sys.argv[2], int(sys.argv[3])) or "")
    elif len(sys.argv) == 3 and sys.argv[1] == "not-me":
        print(from_mail(sys.argv[2], 0, "first", r"(https://\S+/not-me\?t=[\w-]+)"))
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
