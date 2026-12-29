#!/usr/bin/env python3
"""The runner's side of upgrade.sh: whoever visits the server's pages, its owner, and what is measured.

    upgrade.py session STATE.json                       the owner signs in once; that session has to outlive every change
    upgrade.py visitor STATE.json OUT.jsonl WHEN        four requests a second on new connections and four on kept ones, to
                                                        every page in turn, until SIGTERM; no request may go wrong
    upgrade.py processes                                what the agent runs, with the first process of each, and the images
                                                        that the running release names
    upgrade.py settled OUT.jsonl WHEN BEFORE.json       until the agent has replaced what it replaces: what went on as it
                                                        was, a router too when its image did, and how often containerd was
                                                        started
    upgrade.py data STATE.json DATA.json [OUT.jsonl WHEN]   what is in the site's database; with OUT the same as before
    upgrade.py apps STATE.json OUT.jsonl                two apps of the store, and a mark on the disk of the one and in the
                                                        database of the other
    upgrade.py open STATE.json OUT.jsonl WHEN           every page once, and the marks
    upgrade.py newer STATE.json OUT.jsonl               the release that runs makes a project with a database and a sandbox, and
                                                        adds Redis to the site
    upgrade.py older STATE.json OUT.jsonl               the one before it still has that database, and deletes both
    upgrade.py finds STATE.json OUT.jsonl               the site's code finds its Redis without a new start
    upgrade.py work STATE.json OUT.jsonl                the apps are installed over themselves, and the marks are still there
    upgrade.py pages OUT.jsonl WALK.json [BEFORE.json]  what a walk through the console met (pages.mjs)
    upgrade.py measure STATE.json ROUNDS.jsonl WHAT SECONDS   memory at rest, then the speed of a page

env: as tests/one-server/drive.py, and EDGE. NO_STORE=true: the release that runs is from before the app store, and gives
the store's apps no visitors: their pages have to say so, and the visitor looks at the site alone. KNOWN: the answers of
400 and more that are no fault, by commas: a question of the new release for something that these projects lack ("404
/v1/projects/:id/repository"), and what an old one answers wrongly and nobody can change any more ("500 /v1/admin/databases").
STATE.json holds the run's secrets and stays on the runner.
"""
import base64
import http.client
import json
import os
import re
import secrets
import signal
import ssl
import statistics
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
for beside in ("one-server", "apps"):
    sys.path.insert(0, os.path.join(HERE, "..", beside))
import apps  # noqa: E402 - installs apps as a person does
import drive  # noqa: E402 - the gate's own client
import pss  # noqa: E402 - which services are the platform
import speed  # noqa: E402 - wrk, and the CPU caps

step = apps.step
NO_STORE = os.environ.get("NO_STORE") == "true"
KNOWN = {k for k in os.environ.get("KNOWN", "").split(",") if k}


def load(path):
    with open(path) as f:
        return json.load(f)


def save(state, path):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(state, f)


def session(state_path):
    state = load(state_path)
    signed_in = apps.owner(state)
    state["console_cookie"] = next(c.value for c in signed_in.jar if c.name == "__Host-sid")
    save(state, state_path)


def owner(state):
    """The owner with the session of the beginning."""
    me = drive.Client()
    me.opener.addheaders = [("Cookie", f"__Host-sid={state['console_cookie']}")]
    me.secret = state["totp_secret"]
    return me


def of_the_store(state):
    looks = {"miniflux": "/healthcheck"}
    return [urllib.parse.urljoin(app["url"], looks.get(slug, "/")) for slug, app in state.get("apps", {}).items()]


def pages(state):
    """Every page that a visitor looks at. The site's reads its database, and so do Miniflux's: the first begins a session."""
    own = [app["url"] for slug, app in state.get("apps", {}).items() if slug == "miniflux"]
    return [state["app"] + "/"] + ([] if NO_STORE else [urllib.parse.urljoin(url, "/") for url in own] + of_the_store(state))


# ---------------------------------------------------------------- a visitor

EVERY_S = 0.25
CLOSED = (ConnectionResetError, BrokenPipeError, ssl.SSLEOFError, ssl.SSLZeroReturnError)  # RemoteDisconnected is a reset


class Visitor:
    """Asks at fixed times, whether the answer before has come or not: a server that stands still shows in the times."""

    def __init__(self, urls):
        self.urls, self.lock, self.kept, self.seen, self.again = urls, threading.Lock(), {}, [], 0
        self.tls = drive.tls()

    def connection(self, url):
        return http.client.HTTPSConnection(urllib.parse.urlsplit(url).netloc, timeout=30, context=self.tls)

    def answer(self, connection, url):
        parts = urllib.parse.urlsplit(url)
        connection.request("GET", parts.path or "/", headers={"User-Agent": drive.BROWSER, "Accept": "text/html,*/*"})
        return connection.getresponse()

    def ask(self, kept, url, due):
        said, connection = None, None
        try:
            host = urllib.parse.urlsplit(url).netloc
            if kept:
                with self.lock:
                    connection = self.kept[host].pop() if self.kept.get(host) else None
            if connection:
                try:
                    answer = self.answer(connection, url)
                except CLOSED:
                    # The server had closed it before a byte of an answer: a browser asks once more, on a new one.
                    connection.close()
                    connection = None
                    with self.lock:
                        self.again += 1
            if connection is None:
                connection = self.connection(url)
                answer = self.answer(connection, url)
            body = answer.read()
            if not 200 <= answer.status < 400:
                said = f"{answer.status} {' '.join(body[:200].decode(errors='replace').split())}"
            if kept and connection.sock is not None and not said:
                with self.lock:
                    self.kept.setdefault(host, []).append(connection)
            else:
                connection.close()
        except Exception as error:  # noqa: BLE001 - it is what the visitor saw
            said = f"{type(error).__name__}: {error}"
        with self.lock:
            self.seen.append((due, time.time() - due, "kept" if kept else "new", url, said))

    def until(self, over):
        began, n, asking = time.time(), 0, []
        while not over.is_set():
            due = began + n * EVERY_S
            if over.wait(max(0, due - time.time())):
                break
            url = self.urls[n % len(self.urls)]
            for kept in (False, True):
                asking.append(threading.Thread(target=self.ask, args=(kept, url, due), daemon=True))
                asking[-1].start()
            n += 1
        for one in asking:
            one.join(timeout=60)
        with self.lock:
            return list(self.seen), 2 * n


def visitor(state_path, out, when):
    over = threading.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: over.set())
    me, router = Visitor(pages(load(state_path))), ROUTERS["oxarium-router"]
    before = processes()["images"].get(router)
    seen, asked = me.until(over)
    replaced = processes()["images"].get(router) != before

    def judged():
        # "Connections that rest in your app's pool are closed" when the router to the databases is replaced (docs/usage.md).
        # Miniflux keeps one of them. Its pages ask again on a new one, and its health page, which asks only once, says so.
        rested = [s for s in seen if s[3].endswith("/healthcheck") and s[4] == "503 Database Connection Error"]
        said_so = rested if replaced and len(rested) == 1 else []
        wrong = [s for s in seen if s[4] and s not in said_so]
        took = sorted(s[1] for s in seen)
        longest = max(seen, key=lambda s: s[1])
        facts = {
            "asked": asked, "without_an_answer": asked - len(seen), "errors": len(wrong), "asked_again": me.again,
            "median_ms": round(took[len(took) // 2] * 1000), "longest_s": round(longest[1], 2),
            "longest_at": drive.clock(longest[0]), "over_1_s": sum(t > 1 for t in took), "pages": len(me.urls),
            "router_to_the_databases_replaced": replaced, "health_page_found_its_connection_closed": len(rested),
        }
        if wrong or asked != len(seen):
            kinds = {}
            for due, _, how, url, said in wrong:
                kinds.setdefault((how, urllib.parse.urlsplit(url).netloc.split(".")[0], said[:160]), []).append(drive.clock(due))
            facts["wrong"] = [{"connection": h, "page": p, "said": s, "times": len(at), "first": at[0], "last": at[-1]}
                              for (h, p, s), at in sorted(kinds.items(), key=lambda k: -len(k[1]))][:12]
            raise Wrong(facts)
        return facts

    return told(out, f"nobody who visits gets an error: {when}", judged)


class Wrong(Exception):
    """What was found, for the table."""

    def __init__(self, facts):
        super().__init__(json.dumps(facts))
        self.facts = facts


def told(out, what, fn):
    """As `step`, and the facts of a step that went wrong are facts too."""
    facts = {}

    def look():
        try:
            facts.update(fn() or {})
        except Wrong as wrong:
            facts.update(wrong.facts)
            facts["bad"] = True
        return facts

    result = {"test": what, "ok": False}
    try:
        result |= look()
        result["ok"] = not result.pop("bad", False)
    except Exception as error:  # noqa: BLE001 - written down, the next step comes
        result["error"] = " ".join(f"{error}".split())[:1500]
    with open(out, "a") as f:
        f.write(json.dumps(result) + "\n")
    print(("ok   " if result["ok"] else "::error::") + what + " " + json.dumps({k: v for k, v in result.items() if k not in ("test", "ok")}),
          flush=True)
    return result["ok"]


# ---------------------------------------------------------------- the machine

CONTAINERS = """for d in /sys/fs/cgroup/oxarium/*/; do
  p=$(head -n 1 "$d/cgroup.procs"); [ -n "$p" ] || continue
  echo "$(basename "$d") $p $(sed 's/.*) //' "/proc/$p/stat" | cut -d' ' -f20) $(basename "$(readlink "/proc/$p/exe")") $(tr '\\0' ' ' < "/proc/$p/cmdline" | cut -c1-60)"
done; echo "now $(date +%s)"; echo "images $(jq -c .images /opt/oxarium/current/manifest.json)"
"""
ROUTERS = {"oxarium-router": "router", "oxarium-http-router": "http_router"}  # programs, and their images in that file
STARTED, STOPPED = "39f53479d3a045ac8e11786248231fbf", "9d1aaa27d60140bd96365438aad20286"  # systemd's own ids


def processes():
    """The first process of each container, with the moment it was started (ticks since the boot)."""
    out, now, images = {}, 0, {}
    for line in drive.on_machine("sh", "-c", CONTAINERS).splitlines():
        words = line.split(" ", 4)
        if words[0] == "now":
            now = int(words[1])
        elif words[0] == "images":
            images = json.loads(line.split(" ", 1)[1])
        elif len(words) >= 4:
            out[words[0]] = {"pid": int(words[1]), "since": int(words[2]), "program": words[3], "line": (words[4:] or [""])[0]}
    return {"now": now, "containers": out, "images": images}


def containerd(message, since):
    lines = drive.on_machine("journalctl", "--no-pager", "-o", "json", f"--since=@{since}", "UNIT=containerd.service", f"MESSAGE_ID={message}")
    return [int(json.loads(line)["__REALTIME_TIMESTAMP"]) / 1e6 for line in lines.splitlines() if line.startswith("{")]


def settled(out, when, before_path):
    before = load(before_path)

    def look():
        over = processes()["now"]  # the installer's command has just ended
        speed.settled(when)
        now = processes()
        after = now["containers"]
        began = before["now"]
        # A router is a part of the release, and another image replaces it on purpose. With the same image it goes on: its end
        # cuts every connection to a database. A database or an app is somebody's own.
        keeps = {p for p, name in ROUTERS.items() if now["images"].get(name) and before["images"].get(name) == now["images"][name]}
        own = {i: c for i, c in before["containers"].items() if c["program"] in keeps or not c["program"].startswith("oxarium-")}
        gone = [c for i, c in own.items() if after.get(i, {}).get("since") != c["since"]]
        starts, stops = containerd(STARTED, began), containerd(STOPPED, began)
        during = [round(t - began) for t in starts if t <= over]
        facts = {
            "installer_s": over - began, "went_on": len(own) - len(gone), "started_anew": [c["line"] or c["program"] for c in gone],
            "routers_with_the_same_image": sorted(keeps),
            "containerd_started_at_s": during, "containerd_started_later_at_s": [round(t - began) for t in starts if t > over],
            "containerd_stopped_at_s": [round(t - began) for t in stops],
        }
        if len(during) > 1 or any(c["program"] in keeps for c in gone):
            raise Wrong(facts)
        return facts

    return told(out, f"containerd is started once at the most, and what runs goes on: {when}", look)


# ---------------------------------------------------------------- the data


def query(me, state, sql):
    return me.call("POST", f"/v1/databases/{state['database']}/query", {"sql": sql, "read_only": True})["rows"]


def data(state_path, data_path, out=None, when=None):
    state = load(state_path)

    def look():
        me = owner(state)
        ((notes, digest),) = query(me, state, "SELECT count(*)::int, md5(string_agg(id || ' ' || body, ',' ORDER BY id)) FROM notes")
        ((visits,),) = query(me, state, "SELECT n::int FROM visits")
        return {"notes": notes, "digest": digest, "visits": visits}

    if out is None:
        now = look()
        with open(data_path, "w") as f:
            json.dump(now, f)
        print(json.dumps(now))
        return True

    def same():
        before, now = load(data_path), look()
        with open(data_path, "w") as f:
            json.dump(now, f)
        if (before["notes"], before["digest"]) != (now["notes"], now["digest"]) or now["visits"] < before["visits"]:
            raise RuntimeError(f"before {json.dumps(before)}, now {json.dumps(now)}")
        return {"rows": now["notes"], "visits": now["visits"]}

    return told(out, f"the owner is still signed in, and the data are there: {when}", same)


# ---------------------------------------------------------------- apps of the store

APPS = ["miniflux", "memos"]  # one with its database on the shared Postgres, one with SQLite on a disk


def command(me, app, words, **more):
    """Runs it in the app's container, as its owner. On a slow machine the first answer comes before the command's end."""
    at = f"/v1/environments/{app['environment']}/services/{app['service']}/commands"
    done, until = me.call("POST", at, {"command": words, **more}), time.monotonic() + more.get("timeout_s", 60) + 90
    while done["state"] in ("waiting", "running") and time.monotonic() < until:
        done = me.call("GET", f"{at}/{done['id']}?wait_s=20")
    if done["state"] != "ended" or done["exit_code"] != 0:
        raise RuntimeError(f"{words[0]}: {done['state']} {done['exit_code']} {done['problem']} {done['stderr'][:300]}")
    return done["stdout"]


def feeds(app, path, body=None):
    """Miniflux's own API, as the person that it made at its install."""
    who = base64.b64encode(f"{app['user']}:{app['password']}".encode()).decode()
    request = urllib.request.Request(urllib.parse.urljoin(app["url"], path), data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": f"Basic {who}", "Content-Type": "application/json", "User-Agent": drive.BROWSER})
    try:
        with urllib.request.build_opener(urllib.request.HTTPSHandler(context=drive.tls())).open(request, timeout=30) as answer:
            return json.loads(answer.read())
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"Miniflux answers {error.code} {error.read(300).decode(errors='replace')}") from None


def install_apps(state_path, out):
    state = load(state_path)
    me, workspace, ok = apps.owner(state), state["workspace"], True
    state["apps"], state["mark"] = {}, f"mark-{secrets.token_hex(6)}"
    ok &= step(out, "the store has its catalogue", lambda: drive.wait(
        "the catalogue", lambda: {a["slug"] for a in me.call("GET", "/v1/apps")["data"]} >= set(APPS), seconds=300) and {})
    for slug in APPS:
        def one(slug=slug):
            app = me.call("GET", f"/v1/apps/{slug}")
            if not apps.room(me, workspace, slug):
                raise RuntimeError("the server has no memory left for it")
            made = []
            seen = apps.install(me, workspace, {"slug": slug, "values": apps.questions(app)}, app["name"], made)
            environment = next(e for e in me.call("GET", f"/v1/projects/{made[0]['id']}/environments")["data"] if e["kind"] == "production")
            service = next(s for s in me.call("GET", f"/v1/environments/{environment['id']}/services")["data"] if s["service_name"] == slug)
            state["apps"][slug] = {"project": made[0], "url": apps.address(me, made[0]), "environment": environment["id"],
                                   "service": service["service_id"]}
            save(state, state_path)
            return seen

        ok &= step(out, f"{slug} from the store", one)

    def marks():
        if disk := state["apps"].get("memos"):
            command(me, disk, ["sh", "-c", f"echo {state['mark']} > /var/opt/memos/mark"])
        if table := state["apps"].get("miniflux"):
            table["user"] = command(me, table, ["sh", "-c", 'printf %s "$ADMIN_USERNAME"'])
            table["password"] = command(me, table, ["sh", "-c", 'printf %s "$ADMIN_PASSWORD"'])
            feeds(table, "/v1/categories", {"title": state["mark"]})
        save(state, state_path)
        return {}

    return step(out, "a mark on the disk of the one and in the database of the other", marks) and ok


def written(state, me=None):
    """The mark in Miniflux's database, and with `me` also the one on the disk of Memos (a command, so not on every release)."""
    if table := state.get("apps", {}).get("miniflux"):
        if state["mark"] not in [c["title"] for c in feeds(table, "/v1/categories")]:
            raise RuntimeError("Miniflux has lost what was written into its database")
    disk = state.get("apps", {}).get("memos")
    if me and disk and command(me, disk, ["cat", "/var/opt/memos/mark"]).strip() != state["mark"]:
        raise RuntimeError("the disk of Memos has lost what was written on it")


def opened(url):
    began = time.monotonic()
    apps.answers(url, 120)
    return {"answered_after_s": round(time.monotonic() - began, 1)}


def paused(url):
    """The page says that the app does not run: a sentence with 503, not a broken connection."""
    def said():
        try:
            with urllib.request.build_opener(urllib.request.HTTPSHandler(context=drive.tls())).open(url, timeout=10) as answer:
                return answer.status == 503
        except urllib.error.HTTPError as error:
            return error.code == 503 and "not running right now" in error.read(2000).decode(errors="replace")

    drive.wait(f"{url} says that it does not run", said, seconds=60)
    return {}


def look_at_all(state_path, out, when):
    state, ok = load(state_path), True
    for url in pages(state):
        name = urllib.parse.urlsplit(url).netloc.split(".")[0]
        ok &= step(out, f"{name} is open: {when}", lambda url=url: opened(url))
    if NO_STORE:
        for url in of_the_store(state):
            name = urllib.parse.urlsplit(url).netloc.split(".")[0]
            ok &= step(out, f"{name} says that it does not run: {when}", lambda url=url: paused(url))
    elif state.get("apps"):
        ok &= step(out, f"Miniflux reads and shows what is in its database: {when}", lambda: written(state))
    return ok


# What the code of a project does with an add-on: it goes where the variable leads.
REACHES = """import os, socket, urllib.parse
at = urllib.parse.urlsplit(os.environ["REDIS_URL"])
to = socket.create_connection((at.hostname, at.port or 6379), 5)
to.sendall(b"PING\\r\\n")
print(to.recv(64))"""


def reaches_redis(me, state):
    services = me.call("GET", f"/v1/environments/{state['environment']}/services")["data"]
    web = next(s for s in services if s["service_name"] == "web")
    try:
        return bool(command(me, {"environment": state["environment"], "service": web["service_id"]}, ["python3", "-c", REACHES]))
    except RuntimeError as error:
        print(f"not yet: {error}", flush=True)
        return False


def finds(state_path, out):
    state = load(state_path)
    me = apps.owner(state)
    return step(out, "the site's code finds its add-on again after the way forward",
                lambda: drive.wait("its Redis", lambda: reaches_redis(me, state), 60, 2) and {})


def newer(state_path, out):
    state = load(state_path)
    me = apps.owner(state)

    def look():
        project = me.call("POST", f"/v1/workspaces/{state['workspace']}/projects", {"name": "Later"})
        environment = apps.environment_of(me, project)
        me.call("POST", f"/v1/environments/{environment}/database")
        path = f"/v1/environments/{environment}/database"
        database = drive.wait("the database", lambda: (found := me.call("GET", path))["status"] == "ready" and found, 600)
        state["later"] = {"project": project, "path": path, "database": database["id"], "ref": database["ref"]}
        save(state, state_path)
        sandbox = me.call("POST", f"/v1/environments/{environment}/sandboxes", {"memory_mb": 128})["id"]
        drive.wait("a sandbox", lambda: me.call("GET", f"/v1/sandboxes/{sandbox}")["state"] == "running", 300)
        # A right and a group of settings that the older console may have no name for.
        runs = {"name": "runs sandboxes", "scopes": ["projects:read", "sandboxes:run"], "expires_in_days": 1}
        state["later"]["token"] = me.call("POST", f"/v1/workspaces/{state['workspace']}/tokens", runs)["token"]
        save(state, state_path)
        me.call("PUT", "/v1/instance/settings/sandboxes", {"memory_mb": 256})
        return {}

    def add():
        addon = me.call("POST", f"/v1/environments/{state['environment']}/addons", {"slug": "redis"})
        apps.deployed(me, addon["latest_deployment"]["id"])
        me.call("POST", f"/v1/environments/{state['environment']}/restart", {})
        drive.wait("the site's code with its Redis", lambda: reaches_redis(me, state), 300, 2)
        # The older console has no name for what this agent asks for.
        me.call("PATCH", f"/v1/projects/{state['project']}/deploy-settings", {"production_deploys": "approval"})
        agent = {"name": "an agent", "scopes": ["deployments:read", "deployments:write"], "expires_in_days": 1}
        token = me.call("POST", f"/v1/workspaces/{state['workspace']}/tokens", agent)["token"]
        asked = drive.Client(token=token).call("POST", f"/v1/environments/{state['environment']}/addons", {"slug": "valkey"})
        if asked.get("action") != "addon.add":
            raise RuntimeError(f"nobody is asked: {asked}")
        me.call("PATCH", f"/v1/projects/{state['project']}/deploy-settings", {"production_deploys": "auto"})
        return {}

    return step(out, "the new release makes a database and a sandbox", look) & step(out, "and adds Redis to the site", add)


def older(state_path, out):
    state = load(state_path)
    later = state["later"]

    def look():
        me = apps.owner(state)  # who deletes has signed in just now
        me.call("GET", f"/v1/workspaces/{state['workspace']}/approvals")
        names = [token["name"] for token in me.call("GET", f"/v1/workspaces/{state['workspace']}/tokens")["data"]]
        if "runs sandboxes" not in names:
            raise RuntimeError(f"its token is not among {names}")
        drive.Client(token=later["token"]).call("GET", f"/v1/workspaces/{state['workspace']}/projects")
        me.call("GET", "/v1/instance/settings")
        status = me.call("GET", later["path"])["status"]
        if status not in ("ready", "sleeping"):
            raise RuntimeError(f"it is {status}")
        me.call("DELETE", f"/v1/databases/{later['database']}", {"confirm_name": later["ref"]})
        drive.wait("its end", lambda: gone(me, later["path"]), 300)
        me.call("DELETE", f"/v1/projects/{later['project']['id']}", {"confirm_name": later["project"]["name"]})
        return {"was": status}

    what = "the older release has the newer one's database, and deletes it; its approvals, tokens and settings open"
    return step(out, what, look)


def gone(me, path):
    try:
        return me.call("GET", path)["status"] == "deleted"
    except drive.Refused as refused:
        return refused.status == 404


def work(state_path, out):
    state, ok = load(state_path), True
    me = apps.owner(state)
    for slug, app in state["apps"].items():
        def again(app=app):
            took = apps.update(me, app["project"])
            apps.open_pages(me, app["project"])
            return {"again_s": took}

        ok &= step(out, f"{slug} is installed over itself after the way back and forward", again)
    ok &= step(out, "the marks are still there, and a command runs in an app", lambda: written(state, me))
    return ok


# ---------------------------------------------------------------- a walk through the console


def pages_met(out, walk_path, before_path=None):
    """An answer of 500 and more is a fault; one of 400 and more, or a mistake of the page, where the walk before had none."""
    walk = load(walk_path)
    usual = set()
    for page in (load(before_path)["pages"] if before_path else []):
        usual |= {(page["shape"], a["status"], a["path"]) for a in page["answers"]} | {(page["shape"], e) for e in page["errors"]}

    def look():
        wrong, known = [], 0
        for page in walk["pages"]:
            known += sum(f"{a['status']} {a['path']}" in KNOWN for a in page["answers"])
            answers = [a for a in page["answers"] if f"{a['status']} {a['path']}" not in KNOWN
                       and (a["status"] >= 500 or (before_path and (page["shape"], a["status"], a["path"]) not in usual))]
            errors = [e for e in page["errors"] if (page["shape"], e) not in usual]
            if answers or errors or page["empty"]:
                wrong.append({"page": page["path"], "answers": answers, "errors": errors, "empty": page["empty"], "says": page["says"]})
        facts = {"pages": len(walk["pages"]), "of_it_with_a_fault": len(wrong), **({"known_answers": known} if KNOWN else {})}
        for more in ("left", "images_not_looked_up"):
            facts |= {more: walk[more]} if walk.get(more) else {}
        if wrong:
            facts["wrong"] = wrong[:20]
            raise Wrong(facts)
        return facts

    return told(out, f"a walk through the console: {walk['when']}", look)


# ---------------------------------------------------------------- memory and speed

SAMPLES = "/run/one-server-next.jsonl"
SETTLES_S = 60  # after the restart, before a sample counts
REPEATS, SECONDS = 4, 6
ONE_CORE = """import hashlib, time
b, h, t = bytes(1 << 20), hashlib.sha256(), time.perf_counter()
for _ in range(1024): h.update(b)
print(round(1024 / (time.perf_counter() - t)))
"""


def memory(seconds):
    """What each service holds while nobody asks for anything: the middle of the samples, in MiB."""
    drive.on_machine("systemctl", "stop", "oxarium-platform-backup.timer")  # it comes 5 minutes after a start, by chance
    drive.on_machine("systemctl", "reset-failed", "one-server-next")
    drive.on_machine("rm", "-f", SAMPLES)
    drive.on_machine("systemd-run", "--quiet", "--unit", "one-server-next", "python3", "-I", "-B", "/root/one-server/pss.py", SAMPLES)
    time.sleep(seconds)
    drive.on_machine("systemctl", "stop", "one-server-next")
    samples = [json.loads(line) for line in drive.on_machine("cat", SAMPLES, timeout=60).splitlines()]
    late = [s["kib"] for s in samples if s["t"] >= samples[0]["t"] + SETTLES_S]
    if len(late) < 5:
        raise RuntimeError(f"only {len(late)} samples of the memory")
    middle = lambda of: round(statistics.median(of(s) for s in late) / 1024, 1)  # noqa: E731
    found = {group: middle(lambda s, group=group: s.get(group, 0)) for group in sorted({g for s in late for g in s})}
    return {"platform": middle(lambda s: sum(s.get(g, 0) for g in pss.PLATFORM)), **found}


def rates(state):
    """Requests in a second and the middle of the times, each page in turns; and what one core of the machine does by
    itself in the same minutes, because the runner's other tenants are felt in all of them."""
    browser = {"User-Agent": drive.BROWSER}
    asked = {
        "a page, one visitor": (state["app"] + "/plain", 1),
        "a page, 8 at once": (state["app"] + "/plain", 8),
        "a page that reads the database, 8 at once": (state["app"] + "/", 8),
        "a page with a new connection to the database, 2 at once": (state["app"] + "/new", 2),
        "the console's page, 8 at once": (drive.CONSOLE + "/login", 8),
        "a call of the console's API, 8 at once": (drive.CONSOLE + "/v1/meta", 8),
    }
    seen, core = {name: [] for name in asked}, []
    speed.cpu_caps(False)  # the platform's own speed, and not the CPU that an app of the free plan may have
    try:
        for name, (url, clients) in asked.items():
            speed.wrk(url, browser, clients, 2)  # warm
        for turn in range(REPEATS):
            core.append(int(drive.on_machine("python3", "-I", "-c", ONE_CORE, timeout=60)))
            for name in list(asked)[:: 1 if turn % 2 else -1]:
                url, clients = asked[name]
                seen[name].append(speed.wrk(url, browser, clients, SECONDS))
    finally:
        speed.cpu_caps(True)
    out = {}
    for name, runs in seen.items():
        out[name] = {"a_second": round(statistics.median(r["ok"] / r["seconds"] for r in runs), 1),
                     "p50_ms": round(statistics.median(r["p50_ms"] for r in runs), 2),
                     "p95_ms": round(statistics.median(r["p95_ms"] for r in runs), 2),
                     "wrong": sum(r["refused"] + r["broken"] for r in runs)}
    return {"pages": out, "one_core_mib_s": round(statistics.median(core))}


def measure(state_path, rounds_path, what, seconds):
    state = load(state_path)
    line = {"round": what, "memory_mib": memory(int(seconds))}
    line["speed"] = rates(state)
    with open(rounds_path, "a") as f:
        f.write(json.dumps(line) + "\n")
    print(json.dumps(line), flush=True)
    return all(p["wrong"] == 0 for p in line["speed"]["pages"].values())


COMMANDS = {
    "session": (session, 1), "visitor": (visitor, 3), "settled": (settled, 3), "apps": (install_apps, 2), "open": (look_at_all, 3),
    "newer": (newer, 2), "older": (older, 2), "finds": (finds, 2), "work": (work, 2), "measure": (measure, 4),
}


def main(words):
    if words == ["processes"]:
        print(json.dumps(processes()))
        return True
    if words[:1] == ["data"] and len(words) in (3, 5):
        return data(*words[1:])
    if words[:1] == ["pages"] and len(words) in (3, 4):
        return pages_met(*(word for word in words[1:] if word))
    if words[:1] and words[0] in COMMANDS and len(words) == COMMANDS[words[0]][1] + 1:
        return COMMANDS[words[0]][0](*words[1:]) is not False
    sys.exit(__doc__)


if __name__ == "__main__":
    apps.names_lead_to_the_edge() if os.environ.get("EDGE") else None
    sys.exit(0 if main(sys.argv[1:]) else 1)
