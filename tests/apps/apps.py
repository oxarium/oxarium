#!/usr/bin/env python3
"""Installs apps of the catalogue on the installed server as a person does it, one click each, and looks whether they
work: the API side of apps.sh (README.md beside this file).

    apps.py account STATE.json                   the admin's second factor, which the server asks for before it creates anything
    apps.py catalogue CHECKOUT OUT [APP…]        the catalogue of a checkout of oxarium/apps, as its own workflow makes it, in
                                                 the folder OUT, or only these of its apps. One that the rules refuse, or
                                                 whose image is not there, is not in it: OUT/left-out.jsonl says why
    apps.py shards CATALOG.json MACHINES [APP…]  the apps in as many groups, their downloads about equal: a matrix as JSON
    apps.py run STATE.json OUT.jsonl APP…        each app: checked, installed, opened, installed over itself, opened
                                                 again, watched for a while and deleted, before the next one comes; and
                                                 at the end that nothing of any of them is left
    apps.py together STATE.json OUT.jsonl        what a whole server has to do: an update that loads for a long time, an
                                                 install whose download breaks off, WordPress with its content over an
                                                 update, five apps on one Postgres, a docker-compose.yml from a README
    apps.py after STATE.json OUT.jsonl           after a restart of the machine: what `together` left running answers
    apps.py report OUT.jsonl …                   the table, in Markdown; exit 1 when something failed

env: as tests/one-server/drive.py (DOMAIN, CONSOLE, CA, ADMIN_EMAIL, ADMIN_PASSWORD_FILE, SSH_KEY), and EDGE, the address
that every name of the server leads to. CATALOGUE: the catalog.tar.gz that the server has to install from, if it is not the
one that it brings. An app's passwords are made by the server and never printed; what a failed app wrote last is.
"""
import concurrent.futures
import contextlib
import datetime
import hashlib
import html
import http.cookiejar
import importlib.util
import io
import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "one-server"))
import drive  # noqa: E402 - the gate's own client

READY_S = 900  # an install loads the images first
ANSWER_S = 300  # from "ready" to a page
WATCHED_S = 20  # after the second start nothing may start again and again: one of three such times in a row is quiet
GONE_S = 240  # after the last app was deleted: containers have their time to stop
MORE_THAN_SAID = 1.1  # a start is never twice the same (scripts/try.py of oxarium/apps)
SAMPLES = {"email": "someone@example.com", "url": "https://example.com", "number": "1", "secret": "a-long-secret", "text": "text"}


def names_lead_to_the_edge():
    """Every name of the server is one address, and no app has to be in /etc/hosts first."""
    edge, usual = os.environ["EDGE"], socket.getaddrinfo

    def lookup(host, *rest, **more):
        name = host.decode() if isinstance(host, bytes) else host
        return usual(edge if name and name.endswith(f".{drive.DOMAIN}") else host, *rest, **more)

    socket.getaddrinfo = lookup


def account(state_path):
    email, password = os.environ["ADMIN_EMAIL"], open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip()
    me = drive.sign_in(email, password)
    secret = me.call("POST", "/v1/me/mfa/totp")["secret"]
    me.call("POST", "/v1/me/mfa/totp/enable", {"code": drive.totp(secret)})
    workspace = drive.sign_in(email, password, secret).call("GET", "/v1/me")["workspaces"][0]["id"]
    with os.fdopen(os.open(state_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump({"workspace": workspace, "totp_secret": secret}, f)


def owner(state):
    me = drive.sign_in(os.environ["ADMIN_EMAIL"], open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip(), state["totp_secret"])
    me.secret = state["totp_secret"]
    return me


# ---------------------------------------------------------------- one app


class Page:
    """A visitor's browser at an app: follows redirects, keeps cookies, checks the certificate."""

    def __init__(self):
        jar = urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        self.opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=drive.tls()), jar)

    def open(self, url, form=None, timeout=30, **headers):
        """(status, text) of the page; (0, why) while nothing answers. A form is what a person fills in, or a whole body."""
        data = urllib.parse.urlencode(form).encode() if isinstance(form, dict) else form
        headers = {"User-Agent": drive.BROWSER} | {name.replace("_", "-"): value for name, value in headers.items()}
        try:
            with self.opener.open(urllib.request.Request(url, data=data, headers=headers), timeout=timeout) as r:
                return r.status, r.read(2_000_000).decode(errors="replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read(20_000).decode(errors="replace")
        except (OSError, ValueError) as e:
            return 0, str(e)


def is_there(status):
    """A page that wants a password is there too."""
    return 200 <= status < 400 or status in (401, 403)


def answers(url, seconds=ANSWER_S):
    """What the page calls itself, once it is there: so that somebody who reads the table sees that it is the app."""
    began, status, said = time.monotonic(), 0, ""
    while time.monotonic() - began < seconds:
        status, said = Page().open(url)
        if is_there(status):
            title = re.search(r"<title[^>]*>(.*?)</title>", said, re.S | re.I)
            return f"{status} {' '.join(html.unescape(title[1]).split())[:60] if title else 'without a title'}"
        time.sleep(1)
    raise RuntimeError(f"{url} does not answer within {seconds} s: {status} {' '.join(said.split())[:200]}")


# Of each container: its programs, the ports that they listen on, and the last lines of what they write into files of their own.
INSIDE = """
import glob, json, os, time
out = {}
for folder in glob.glob("/sys/fs/cgroup/oxarium/i-*"):
    said = []
    try:
        pids = open(folder + "/cgroup.procs").read().split()
        root = f"/proc/{pids[0]}/"
        of = lambda pid: open(f"/proc/{pid}/stat").read().rpartition(")")[2].split()
        said.append("programs: " + ", ".join(f"{open(f'/proc/{p}/comm').read().strip()} {of(p)[0]} {of(p)[17]} threads" for p in pids[:12]))
        rows = [line.split() for name in ("tcp", "tcp6") for line in open(root + "net/" + name).read().splitlines()[1:]]
        said.append("listens on: " + (", ".join(sorted({str(int(r[1].rsplit(":")[-1], 16)) for r in rows if r[3] == "0A"})) or "nothing"))
        for where, _, names in os.walk(root + "root/var/log"):
            for path in (os.path.join(where, name) for name in names):
                if not os.path.islink(path) and os.path.isfile(path) and os.path.getsize(path) and time.time() - os.path.getmtime(path) < 900:
                    with open(path, "rb") as f:
                        f.seek(max(0, os.path.getsize(path) - 6000))
                        lines = f.read().decode("utf-8", "replace").splitlines()[-14:]
                    said += [path.removeprefix(root + "root")] + ["  " + line[:400] for line in lines]
    except (OSError, IndexError, ValueError) as error:
        said.append(f"not readable: {error}")
    out[os.path.basename(folder)] = said[:80]
print(json.dumps(out))
"""
inside = {}  # what was seen last of an app that takes long


def end_of_log(me, deployment):
    """The end of a failed deployment's log, for whoever repairs it."""
    with contextlib.suppress(Exception):
        time.sleep(5)  # its last lines come a moment later than its end
        lines = me.call("GET", f"/v1/deployments/{deployment}/logs?direction=backward&limit=80")["data"]
        print(*(f"    {one['line'][:300]}" for one in sorted(lines, key=lambda one: one["ts"])), sep="\n", flush=True)


def deployed(me, deployment, seconds=READY_S):
    """Seconds until the deployment runs."""
    began = looked = time.monotonic()
    inside.clear()

    def over():
        nonlocal looked
        if time.monotonic() - looked > 100:
            looked = time.monotonic()
            with contextlib.suppress(Exception):  # it is for whoever repairs the app, and no part of the test
                seen = json.loads(drive.on_machine("python3", "-I", "-B", "-c", INSIDE))
                inside.clear()
                inside.update(seen)
        d = me.call("GET", f"/v1/deployments/{deployment}")
        if d["status"] in ("failed", "canceled", "superseded"):
            end_of_log(me, deployment)
            raise RuntimeError(f"deployment {d['status']}: {d.get('status_message')} {d.get('status_detail') or ''}".strip())
        return d["status"] == "ready"

    drive.wait("the deployment", over, seconds=seconds, every=1)
    return round(time.monotonic() - began, 1)


def install(me, workspace, body, name, projects):
    """Checks and installs, and says how long it took from the click to a page that answers. The project comes to
    `projects` as soon as there is one: a failed install leaves one too."""
    check = me.call("POST", f"/v1/workspaces/{workspace}/apps/check", body)
    if check["errors"]:
        raise RuntimeError("the check refuses it: " + "; ".join(f"{e['code']} {e.get('service') or ''} {e['message']}" for e in check["errors"]))
    began = time.monotonic()
    made = me.call("POST", f"/v1/workspaces/{workspace}/apps", {**body, "name": name})
    projects.append(made["project"])
    ready = deployed(me, made["deployment_id"])
    pages = open_pages(me, made["project"])
    return {
        "ready_s": ready,
        "open_s": round(time.monotonic() - began, 1),
        "pages": pages,
        "notes": sorted({n["code"] for n in check["notes"]}),
        "shared_postgres": any(d["shared"] for d in check["databases"]),
        "services": len(check["services"]),
        "disks": len(check["volumes"]),
        "download_mb": round((check["download_bytes"] or 0) / 1e6),
    }


def open_pages(me, project):
    """What each of the app's pages calls itself, by its address."""
    app = me.call("GET", f"/v1/projects/{project['id']}/app")
    urls = [w["url"] for w in app["web"]]
    if not urls or None in urls:
        raise RuntimeError("the app has no address")
    return {url: answers(url) for url in urls}


def update(me, project, change=None):
    """To the newest version, or the same again when it is that, or to a changed file: the seconds until it runs."""
    return deployed(me, me.call("POST", f"/v1/projects/{project['id']}/app/update", change or {})["deployment_id"])


def confirmed(me, ask):
    """What wants a recent sign-in: a run takes longer than one lasts."""
    try:
        return ask()
    except RuntimeError as error:
        if "recent_sign_in_required" not in f"{error}":
            raise
    me.call("POST", "/v1/auth/confirm", {"code": drive.totp(me.secret)})
    return ask()


def remove(me, project):
    confirmed(me, lambda: me.call("DELETE", f"/v1/projects/{project['id']}", {"confirm_name": project["name"]}))


# ---------------------------------------------------------------- what an app does on the machine


def environment_of(me, project):
    found = me.call("GET", f"/v1/projects/{project['id']}/environments")["data"]
    return next(e["id"] for e in found if e["kind"] == "production")


# What Docker counts as an app's memory: all but the files that the kernel has read and nobody has asked for since.
MEMORY = """
import glob, json, os
out = {}
for folder in glob.glob("/sys/fs/cgroup/oxarium/i-*"):
    try:
        now = int(open(folder + "/memory.current").read())
        parts = dict(line.split() for line in open(folder + "/memory.stat"))
    except OSError:
        continue
    out[os.path.basename(folder)] = now - int(parts.get("inactive_file", 0))
print(json.dumps(out))
"""


def watched(me, project):
    """The MiB of each service, a while after its start. None of them may have stopped for no good reason until then, or
    start again and again. One that had to wait for another may have done so once or twice."""
    path = f"/v1/environments/{environment_of(me, project)}/services"
    seen = lambda: {s["service_name"]: s for s in me.call("GET", path)["data"]}  # noqa: E731
    starts = lambda service: sum(i["restarts"] for i in service["instances"])  # noqa: E731

    def wrong(before, service):
        # A job that has ended well is `stopped`, without a word why.
        name, status, why = service["service_name"], service["status"], service["status_message"]
        if status not in ("running", "sleeping", "scheduled") and (status, why) != ("stopped", None):
            return f"{name} is {status} {why or ''}".strip()
        return f"{name} starts again and again" if name in before and starts(service) > starts(before[name]) else None

    services = seen()
    for _ in range(3):
        before = services
        time.sleep(WATCHED_S)
        services = seen()
        bad = [said for said in (wrong(before, service) for service in services.values()) if said]
        if not bad:
            break
    else:
        raise RuntimeError("its page answers, but " + ", ".join(bad))
    groups = json.loads(drive.on_machine("python3", "-I", "-B", "-c", MEMORY))
    of = lambda service: [b for g, b in groups.items() for i in service["instances"] if g.startswith(f"i-{i['id']}-")]  # noqa: E731
    return {name: round(sum(of(service)) / (1 << 20)) for name, service in services.items() if of(service)}


def ended_for_memory(since):
    """What the machine's kernel has ended since then because there was no memory left."""
    lines = drive.on_machine("journalctl", "--no-pager", "-k", "-o", "cat", "--since", f"@{int(since)}").splitlines()
    return [found[1] for found in (re.search(r"oom-kill:.*task=([^,]+)", line) for line in lines) if found]


def last_words(me, project, lines=12):
    """The last lines of each of its services: why it failed, for whoever repairs it."""
    page = me.call("GET", f"/v1/environments/{environment_of(me, project)}/logs?limit=400")
    out = {}
    for one in page["data"]:  # the newest first
        of = out.setdefault(one.get("service_name") or "?", [])
        if len(of) < lines:
            of.insert(0, one["line"][:300])
    names = {i["id"]: s["service_name"] for s in me.call("GET", f"/v1/environments/{environment_of(me, project)}/services")["data"] for i in s["instances"]}
    for folder, said in inside.items():
        out[f"in {next((name for i, name in names.items() if folder.startswith(f'i-{i}-')), folder)}"] = said
    return out


def all_words(me, project, path, pages=40):
    """Everything its services have said, the oldest first: an app that starts again and again has its first error there."""
    where = f"/v1/environments/{environment_of(me, project)}/logs?direction=forward&limit=1000"
    more = ""
    with open(path, "a") as f:
        for _ in range(pages):
            page = me.call("GET", where + more)
            for one in page["data"]:
                f.write(f"{one['ts']} {one.get('service_name') or '?'} | {one['line']}\n")
            if not page["next_cursor"]:
                break
            more = f"&cursor={urllib.parse.quote(page['next_cursor'], safe='')}"


def ids_of(me, project):
    """What its containers and its disks are called on the machine."""
    services = me.call("GET", f"/v1/environments/{environment_of(me, project)}/services")["data"]
    app = me.call("GET", f"/v1/projects/{project['id']}/app")
    return {i["id"] for s in services for i in s["instances"]}, {v["id"] for v in app["volumes"]}


# Where the agent and containerd keep something that has a container's or a disk's id in its name.
PLACES = ["/sys/fs/cgroup/oxarium", "/run/oxarium-node", "/run/containerd", "/run/netns", "/var/lib/oxarium-node"]


def left_over(ids):
    names = [word for id in sorted(ids) for word in ("-o", "-name", f"*{id}*")][1:]
    return drive.on_machine("find", *PLACES, "(", *names, ")", "-prune", "-print", timeout=120).splitlines() if ids else []


def platform(sql):
    """Something that the control plane's own database says or does."""
    return drive.on_machine("sh", "-c", 'cd / && sudo -u postgres psql -XqAt -v ON_ERROR_STOP=1 -d oxarium -c "$1"', "sh", sql)


KEPT = """SELECT (SELECT count(*) FROM service_volumes WHERE deleted_at IS NOT NULL)
             + (SELECT count(*) FROM app_databases WHERE delete_after IS NOT NULL AND deleted_at IS NULL)"""


def nothing_is_left(deleted):
    """Whether anything of the deleted apps is left: a list of (result, ids of its containers, of its disks, its addresses).
    Their disks and databases are kept for a day, in case somebody wants them back: here that day is over at once."""
    def until(what, ids, kept=lambda: 0):
        """What is left of them when it has taken too long."""
        with contextlib.suppress(RuntimeError):
            drive.wait(what, lambda: not kept() and not left_over(ids), GONE_S, 2)
            return [], 0
        return left_over(ids), kept()

    began = time.monotonic()
    containers, _ = until("the containers are gone", {id for _, of, _, _ in deleted for id in of})
    after = time.monotonic()
    platform("UPDATE service_volumes SET delete_after = now() WHERE deleted_at IS NOT NULL")
    platform("UPDATE app_databases SET delete_after = now() WHERE delete_after IS NOT NULL AND deleted_at IS NULL")
    disks, kept = until("the disks and databases are gone", {id for _, _, of, _ in deleted for id in of}, lambda: int(platform(KEPT)))
    print(f"after the last app: its containers {after - began:.0f} s, all disks and databases {time.monotonic() - after:.0f} s", flush=True)
    for result, containers_of, disks_of, urls in deleted:
        left = [path for path in containers + disks if any(id in path for id in containers_of | disks_of)]
        left += [f"{url} still answers" for url in urls if is_there(Page().open(url)[0])]
        if left:
            result |= {"ok": False, "error": f"{result.get('error', '')} It is deleted, and there is still {', '.join(left[:5])}".strip()}
    # A database has no name that says whose it was.
    return f"the console still has {kept} of their disks and databases" if kept else None


def questions(app):
    """What an install has to answer: only what has neither a default nor may stay empty."""
    out = {}
    for q in app["questions"]:
        if q["default"] is None and not q["optional"]:
            out[q["name"]] = q["choices"][0] if q["type"] == "choice" else SAMPLES[q["type"]]
    return out


def room(me, workspace, slug, seconds=180):
    """Waits until the app before is gone and this one has the memory it needs. False: it never has."""
    began = time.monotonic()
    while True:
        check = me.call("POST", f"/v1/workspaces/{workspace}/apps/check", {"slug": slug, "values": {}})
        free, needs = check["memory_free_mb"], check["memory_mb"]
        if free is None or needs is None or free >= needs:
            return True
        if time.monotonic() - began > seconds:
            return False
        time.sleep(3)


def when(text):
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))


def catalogue_is_there(me):
    """Waits until the server installs from the catalogue that it shall, and says which apps are in it."""
    made = None
    if os.environ.get("CATALOGUE"):
        with tarfile.open(os.environ["CATALOGUE"]) as archive:
            made = when(json.load(archive.extractfile("catalog.json"))["generated_at"])

    def there():
        said = me.call("GET", "/v1/apps")
        return said["generated_at"] and (made is None or when(said["generated_at"]) == made) and {a["slug"] for a in said["data"]}

    return drive.wait("the catalogue", there, seconds=300)


def why_left_out(slug):
    lines = drive.on_machine("journalctl", "--no-pager", "-u", "oxarium-backend", "-o", "cat").splitlines()
    said = [one for one in lines if "is left out" in one and re.search(rf"\b{re.escape(slug)}\b", one)]
    return said[-1][:800] if said else "its log does not say why"


def run(state_path, out_path, slugs):
    state = json.load(open(state_path))
    me, workspace, results, deleted = owner(state), state["workspace"], [], []
    known = catalogue_is_there(me)

    def note(result):
        """The last line of an app is the one that counts."""
        with open(out_path, "a") as f:
            f.write(json.dumps(result) + "\n")

    for slug in slugs:
        result, projects, pages, ids, began = {"app": slug, "ok": False}, [], {}, (set(), set()), time.time()
        try:
            if slug not in known:
                raise RuntimeError(f"the console does not take it: {why_left_out(slug)}")
            app = me.call("GET", f"/v1/apps/{slug}")
            result["name"], result["memory_mb"] = app["name"], app["memory_mb"]
            result["room"] = room(me, workspace, slug)
            result["asked"] = questions(app)
            result |= install(me, workspace, {"slug": slug, "values": result["asked"]}, app["name"], projects)
            pages, ids = result["pages"], ids_of(me, projects[0])
            if slug in MORE:
                result["notes"] = [*result["notes"], MORE[slug](next(iter(pages)), ids[0])]
            sign_in = signs_in(me, projects[0], slug, next(iter(pages)))
            # The same again over itself: new containers on the same disks and the same database.
            result["again_s"] = update(me, projects[0])
            result["pages_again"] = open_pages(me, projects[0])
            if sign_in == "ok":
                sign_in = signs_in(me, projects[0], slug, next(iter(pages)), again=True)
            if sign_in:
                result["sign_in"] = sign_in
            result["took_mb"] = watched(me, projects[0])
            if ended := ended_for_memory(began):
                raise RuntimeError(f"the kernel has ended {', '.join(ended)}: there was no memory left")
            result["ok"] = True
        except Exception as error:  # noqa: BLE001 - written down, the next app comes
            result["error"] = " ".join(f"{error}".split())[:1500]
        for project in projects:
            if not result["ok"]:
                with contextlib.suppress(Exception):
                    result["last_words"] = last_words(me, project)
                try:
                    all_words(me, project, pathlib.Path(out_path).with_name(f"{slug}.log"))
                except Exception as error:  # noqa: BLE001
                    print(f"{slug}: its log could not be kept: {error}", flush=True)
            with contextlib.suppress(Exception):  # whatever became of it, it is deleted
                now = ids_of(me, project)
                ids = (ids[0] | now[0], ids[1] | now[1])
            try:
                remove(me, project)
                deleted.append((result, *ids, pages))
            except Exception as error:  # noqa: BLE001
                result |= {"ok": False, "error": f"{result.get('error', '')} not deleted: {error}".strip()[:1500]}
        results.append(result)
        note(result)
        print(line(result), flush=True)
        for service, lines in result.get("last_words", {}).items():
            print("\n".join(f"     {service} | {one}" for one in lines), flush=True)
    were = [result["ok"] for result in results]
    more = nothing_is_left(deleted) if deleted else None
    for was, result in zip(were, results):
        if was and not result["ok"]:
            note(result)
            print(line(result), flush=True)
    if deleted:
        rest = {"test": f"nothing is left of {len(deleted)} deleted apps", "ok": not more and were == [r["ok"] for r in results], "seconds": 0}
        note(rest | ({"error": more} if more else {}))
        print(line(rest), flush=True)
    return bool(more) or not all(result["ok"] for result in results)


# ---------------------------------------------------------------- the whole server

# From the page of the image `wordpress` on Docker Hub, unchanged: what people paste.
README_FILE = """\
services:

  wordpress:
    image: wordpress
    restart: always
    ports:
      - 8080:80
    environment:
      WORDPRESS_DB_HOST: db
      WORDPRESS_DB_USER: exampleuser
      WORDPRESS_DB_PASSWORD: examplepass
      WORDPRESS_DB_NAME: exampledb
    volumes:
      - wordpress:/var/www/html

  db:
    image: mysql:8.0
    restart: always
    environment:
      MYSQL_DATABASE: exampledb
      MYSQL_USER: exampleuser
      MYSQL_PASSWORD: examplepass
      MYSQL_RANDOM_ROOT_PASSWORD: '1'
    volumes:
      - db:/var/lib/mysql

volumes:
  wordpress:
  db:
"""
ON_ONE_POSTGRES = ["miniflux", "vikunja", "listmonk", "umami", "forgejo"]
WORDPRESS_S = 90  # from the click to the page, on 2 GB (apps.md, exit criteria)
TITLE = "The shop on the corner"


# One service, and another image under the same name: a small one that is there at once, and one that takes its time.
SMALL_FILE = """\
services:
  web:
    image: traefik/whoami:v1.11
    ports: ["8080:80"]
"""
SMALL_AGAIN = SMALL_FILE.replace("v1.11", "v1.10")
LARGE_FILE = """\
services:
  web:
    image: python:3.14
    command: ["python", "-m", "http.server", "80"]
    ports: ["8080:80"]
"""
SLOW_LINE = "5 mbytes/second"
LOADS_S = 30  # less than that says nothing
LONGER_S = 5  # than the same without a download


@contextlib.contextmanager
def slow_line():
    """The machine loads from the registries as over 40 Mbit/s: what comes faster is dropped, and TCP slows down."""
    drive.on_machine(
        "nft",
        "table inet slow_line { chain input { type filter hook input priority 10; policy accept; "
        f'iifname != "lo" tcp sport 443 limit rate over {SLOW_LINE} burst 1 mbytes counter drop; }}; }}',
    )
    try:
        if SLOW_LINE not in drive.on_machine("nft", "list", "table", "inet", "slow_line"):
            raise RuntimeError("the machine's line could not be slowed down")
        yield
    finally:
        drive.on_machine("nft", "delete", "table", "inet", "slow_line")


# Runs on the machine. As soon as a layer is coming in, every connection that root has to a registry is reset, and every
# new one is refused, for some seconds: to containerd it is the same as a registry that goes away.
CUT = """
import glob, os, subprocess, sys, time
def coming():
    try:
        return sum(map(os.path.getsize, glob.glob("/var/lib/containerd/io.containerd.content.v1.content/ingest/*/data")))
    except FileNotFoundError:  # that layer was there a moment ago
        return 0
until = time.monotonic() + 300
while coming() < 1 << 20:
    if time.monotonic() > until:
        sys.exit("nothing was loaded")
    time.sleep(0.02)
subprocess.run(["nft", "table inet cut_line { chain output { type filter hook output priority 10; policy accept; "
    "meta skuid 0 tcp dport 443 counter reject with tcp reset; }; }"], check=True)
time.sleep(4)
print(subprocess.run(["nft", "list", "table", "inet", "cut_line"], capture_output=True, text=True).stdout)
subprocess.run(["nft", "delete", "table", "inet", "cut_line"], check=True)
"""
BROKE_OFF = "the image's transfer broke off"


@contextlib.contextmanager
def cut_line(seen):
    """The machine's line to the registries is cut for four seconds in the middle of a download. `seen` says afterwards
    how many packets met nobody, and how often the agent asked for an image once more."""
    began = drive.on_machine("date", "+@%s")
    drive.on_machine("systemctl", "reset-failed", "cut-line.service")
    drive.on_machine("systemd-run", "--quiet", "--unit", "cut-line", "python3", "-I", "-B", "-c", CUT)
    try:
        yield
        said = drive.on_machine("journalctl", "--no-pager", "-u", "cut-line", "-o", "cat", "--since", began)
        refused = re.search(r"counter packets (\d+)", said)
        agent = drive.on_machine("journalctl", "--no-pager", "-u", "oxarium-node", "-o", "cat", "--since", began)
        seen |= {"refused": int(refused[1]) if refused else 0, "asked_again": agent.count(BROKE_OFF)}
    finally:
        drive.on_machine("systemctl", "stop", "cut-line.service")
        drive.on_machine("nft", "delete", "table", "inet", "cut_line")


def away(me, project, url, change):
    """An update while somebody looks at the page all the time: how long the images took, and the longest time without
    an answer."""
    over, seen = threading.Event(), {"away_s": 0.0}

    def look():
        last = time.monotonic()
        while True:
            done = over.is_set()
            status, _ = Page().open(url, timeout=10)
            now = time.monotonic()
            if 200 <= status < 400:
                seen["away_s"], last = max(seen["away_s"], now - last), now
                if done:
                    return
            elif now - last > ANSWER_S:
                seen["away_s"] = now - last
                return
            time.sleep(0.2)

    visitor = threading.Thread(target=look)
    visitor.start()
    began, waited = time.monotonic(), 0.0
    try:
        deployment = me.call("POST", f"/v1/projects/{project['id']}/app/update", change)["deployment_id"]
        while True:
            d = me.call("GET", f"/v1/deployments/{deployment}")
            if d["awaited_images"]:
                waited = time.monotonic() - began
            if d["status"] == "ready":
                break
            if d["status"] in ("failed", "canceled", "superseded") or time.monotonic() - began > READY_S:
                raise RuntimeError(f"deployment {d['status']}: {d.get('status_message')} {d.get('status_detail') or ''}".strip())
            time.sleep(0.5)
    finally:
        over.set()
        visitor.join()
    return round(waited, 1), round(seen["away_s"], 1)


def address(me, project):
    return me.call("GET", f"/v1/projects/{project['id']}/app")["web"][0]["url"]


def write_wordpress(url):
    """Its own first page, filled in as a person does."""
    status, said = Page().open(
        urllib.parse.urljoin(url, "/wp-admin/install.php?step=2"),
        {
            "weblog_title": TITLE,
            "user_name": "owner",
            "admin_password": "a-long-password-0815",
            "admin_password2": "a-long-password-0815",
            "admin_email": "owner@example.com",
            "Submit": "Install WordPress",
            "language": "",
        },
        timeout=120,
    )
    if status != 200 or "Success" not in said:
        raise RuntimeError(f"WordPress's own installer: {status} {' '.join(re.sub('<[^>]+>', ' ', said).split())[:300]}")


def shows_title(url):
    status, said = Page().open(url)
    if status != 200 or TITLE not in html.unescape(said):
        raise RuntimeError(f"{url} does not show what was written: {status}")


def step(out_path, what, fn):
    result, began = {"test": what, "ok": False}, time.monotonic()
    try:
        result |= fn() or {}
        result["ok"] = True
    except Exception as error:  # noqa: BLE001 - written down, the next step comes
        result["error"] = " ".join(f"{error}".split())[:1500]
    result["seconds"] = round(time.monotonic() - began, 1)
    with open(out_path, "a") as f:
        f.write(json.dumps(result) + "\n")
    print(line(result), flush=True)
    return result["ok"]


def together(state_path, out_path):
    state = json.load(open(state_path))
    me, workspace, kept, ok = owner(state), state["workspace"], [], True
    drive.wait("the catalogue", lambda: len(me.call("GET", "/v1/apps")["data"]) > 0, seconds=180)

    def stays_open():
        projects = []
        install(me, workspace, {"compose": SMALL_FILE}, "Stays open", projects)
        url = address(me, projects[0])
        _, usual = away(me, projects[0], url, {"compose": SMALL_AGAIN})
        with slow_line():
            loaded, longest = away(me, projects[0], url, {"compose": LARGE_FILE})
        if "Directory listing" not in Page().open(url)[1]:
            raise RuntimeError("the new version is not the one that answers")
        remove(me, projects[0])
        seen = {"loaded_s": loaded, "away_s": longest, "away_without_a_download_s": usual}
        if loaded < LOADS_S:
            raise RuntimeError(f"the image was there after {loaded} s, too fast to say anything: {json.dumps(seen)}")
        if longest > usual + LONGER_S:
            raise RuntimeError(f"the page was away while the image was loaded: {json.dumps(seen)}")
        return seen

    def breaks_off():
        app, projects, seen = me.call("GET", "/v1/apps/changedetection"), [], {}
        with cut_line(seen):
            made = install(me, workspace, {"slug": "changedetection", "values": questions(app)}, app["name"], projects)
        remove(me, projects[0])
        seen["open_s"] = made["open_s"]
        if not seen["refused"] or not seen["asked_again"]:
            raise RuntimeError(f"nothing broke off: {json.dumps(seen)}")
        return seen

    def wordpress():
        projects = []
        seen = install(me, workspace, {"slug": "wordpress"}, "WordPress", projects)
        url = address(me, projects[0])
        write_wordpress(url)
        shows_title(url)
        update(me, projects[0])
        answers(url)
        shows_title(url)
        kept.append({"url": url, "title": TITLE})
        if seen["open_s"] > WORDPRESS_S:
            raise RuntimeError(f"the page came {seen['open_s']} s after the click, not within {WORDPRESS_S}")
        return {"open_s": seen["open_s"]}

    def five():
        for slug in ON_ONE_POSTGRES:
            app, projects = me.call("GET", f"/v1/apps/{slug}"), []
            seen = install(me, workspace, {"slug": slug, "values": questions(app)}, app["name"], projects)
            if not seen["shared_postgres"]:
                raise RuntimeError(f"{slug} brought a Postgres of its own")
            kept.append({"url": address(me, projects[0])})
        shared = me.call("GET", f"/v1/workspaces/{workspace}/apps/database")
        if len(shared["apps"]) != len(ON_ONE_POSTGRES):
            raise RuntimeError(f"the shared Postgres holds {len(shared['apps'])} apps")
        return {"apps": len(shared["apps"])}

    def own_file():
        projects = []
        seen = install(me, workspace, {"compose": README_FILE}, "From a README", projects)
        url = address(me, projects[0])
        write_wordpress(url)
        shows_title(url)
        kept.append({"url": url, "title": TITLE})
        return {"open_s": seen["open_s"], "notes": seen["notes"]}

    ok &= step(out_path, "an update leaves the page open until its images are there", stays_open)
    ok &= step(out_path, "an app is there although the download of its image broke off", breaks_off)
    ok &= step(out_path, f"WordPress within {WORDPRESS_S} s of the click, its content there after an update", wordpress)
    ok &= step(out_path, f"{len(ON_ONE_POSTGRES)} apps on one Postgres", five)
    ok &= step(out_path, "a docker-compose.yml from a README, unchanged", own_file)
    state["kept"] = kept
    with open(state_path, "w") as f:
        json.dump(state, f)
    return not ok


def after(state_path, out_path):
    state = json.load(open(state_path))

    def all_back():
        for one in state["kept"]:
            answers(one["url"], 300)
            if "title" in one:
                shows_title(one["url"])
        return {"apps": len(state["kept"])}

    return not step(out_path, "after a restart of the server every app is back, with its content", all_back)


# ---------------------------------------------------------------- the catalogue of a branch, groups and the report


# Its own script, and a registry that has had enough questions is asked again a little later, for that image alone.
PATIENT = """
import sys, time
sys.path.insert(0, "scripts")
import catalog
ask = catalog.resolve
def patient(image):
    for wait in (10, 30, 60, 120, None):
        try:
            return ask(image)
        except OSError as error:
            if wait is None or getattr(error, "code", 429) not in (429, 500, 502, 503, 504):
                raise
            print(f"{image}: {error}, once more in {wait} s", flush=True)
            time.sleep(wait)
catalog.resolve = patient
catalog.main()
"""


def catalogue(checkout, out, *wanted):
    checkout, out, left_out = pathlib.Path(checkout), pathlib.Path(out), {}

    def script(*command):
        return subprocess.run([sys.executable, "-B", *command], cwd=checkout, capture_output=True, text=True)

    def leave_out(slug, why):
        left_out[slug] = " ".join(why.split())
        shutil.rmtree(checkout / "apps" / slug)
        print(f"left out: {slug}: {left_out[slug]}", flush=True)

    slugs = sorted(p.name for p in (checkout / "apps").iterdir() if p.is_dir())
    if unknown := sorted(set(wanted) - set(slugs)):
        sys.exit(f"not in the catalogue: {', '.join(unknown)}")
    for slug in set(slugs) - set(wanted) if wanted else ():
        shutil.rmtree(checkout / "apps" / slug)
    slugs = sorted(wanted or slugs)
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        for slug, checked in zip(slugs, pool.map(lambda slug: script("scripts/check.py", slug), slugs)):
            if checked.returncode:
                said = [one.strip() for one in checked.stdout.splitlines() if one.startswith("    ")]
                leave_out(slug, "the rules refuse it: " + ("; ".join(said) or checked.stderr[-500:]))
    for _ in range(3):
        built = script("-c", PATIENT)
        print(built.stdout + built.stderr, end="", flush=True)
        if built.returncode == 0:
            break
        missing = dict(re.findall(r"(?m)^(\S+): (.+)$", built.stderr))
        for folder in [p for p in (checkout / "apps").iterdir() if p.is_dir()]:
            images = re.findall(r"""(?m)^\s*image:\s*["']?([^"'\s#]+)""", (folder / "docker-compose.yml").read_text())
            if not_there := sorted({f"{image}: {missing[image]}" for image in images if image in missing}):
                leave_out(folder.name, "its image is not there: " + "; ".join(not_there))
    else:
        sys.exit("the catalogue cannot be built")
    out.mkdir(parents=True, exist_ok=True)
    shutil.copy(checkout / "dist" / "catalog.tar.gz", out)
    with open(out / "left-out.jsonl", "w") as f:
        for slug, why in sorted(left_out.items()):
            f.write(json.dumps({"app": slug, "ok": False, "error": why}) + "\n")


SMALL_MIB, LARGE_MIB = 4096, 12288  # the machines
FITS_MIB = 2400  # what one app may take of the small one


def shards(catalog, machines, wanted):
    apps = {a["slug"]: a for a in json.load(open(catalog))["apps"]}
    with contextlib.suppress(FileNotFoundError), open(os.path.join(os.path.dirname(catalog), "left-out.jsonl")) as f:
        left_out = {json.loads(each)["app"] for each in f}
        wanted = [w for w in wanted if w not in left_out] or ([] if not wanted else ["-"])
    if wanted == ["-"]:
        return print("[]")
    unknown = [w for w in wanted if w not in apps]
    if unknown:
        sys.exit(f"not in the catalogue: {', '.join(unknown)}")

    def weight(slug):  # a download, and what starting takes
        return sum(i.get("bytes") or 0 for i in apps[slug]["images"].values()) + 200_000_000

    def in_groups(slugs, machines, mib):
        groups = [[] for _ in range(min(machines, len(slugs)))]
        for slug in sorted(slugs, key=weight, reverse=True):
            min(groups, key=lambda g: sum(map(weight, g))).append(slug)
        return [{"apps": " ".join(sorted(g)), "memory": str(mib)} for g in groups]

    large = [slug for slug in wanted or apps if apps[slug]["settings"]["memory"] > FITS_MIB]
    small = [slug for slug in wanted or apps if slug not in large]
    for_large = min(-(-len(large) // 4), max(1, machines // 3)) if large else 0
    groups = in_groups(small, max(1, machines - for_large), SMALL_MIB) + in_groups(large, for_large, LARGE_MIB)
    print(json.dumps([{"name": str(i + 1), **g} for i, g in enumerate(groups)]))


UPLOAD_MB = 300  # more than the programs in between may keep of it
KEEPS_MB = 100
# On the machine, until /run/uploaded is there: by how many MiB each program's own memory grew, and how much less was left.
GROWS = r"""
import glob, json, os, re, time
def now():
    seen = {"the server": -int(re.search(r"MemAvailable: *(\d+)", open("/proc/meminfo").read())[1]) << 10}
    for stat in glob.glob("/sys/fs/cgroup/oxarium/*/memory.stat") + glob.glob("/sys/fs/cgroup/system.slice/*.service/memory.stat"):
        try:
            seen[stat.split("/")[-2]] = int(re.search(r"(?m)^anon (\d+)", open(stat).read())[1])
        except OSError:
            pass
    return seen
first = most = now()
while not os.path.exists("/run/uploaded"):
    time.sleep(0.1)
    most = most | {name: max(bytes, most.get(name, bytes)) for name, bytes in now().items()}
os.remove("/run/uploaded")
print(json.dumps({name: (bytes - first.get(name, 0)) >> 20 for name, bytes in most.items()}))
"""


class LargeFile:
    """A form with a large file in it, made while it is sent."""

    def __init__(self, fields, name, megabytes):
        mark, self.megabytes, self.digest = "a-form-with-a-large-file", megabytes, hashlib.sha256()
        parts = "".join(f'--{mark}\r\nContent-Disposition: form-data; name="{field}"\r\n\r\n{value}\r\n' for field, value in fields.items())
        file = f'--{mark}\r\nContent-Disposition: form-data; name="0"; filename="{name}"\r\nContent-Type: application/octet-stream\r\n\r\n'
        self.before, self.after = (parts + file).encode(), f"\r\n--{mark}--\r\n".encode()
        self.headers = {
            "Content_Type": f"multipart/form-data; boundary={mark}",
            "Content_Length": str(len(self.before) + megabytes * 1_000_000 + len(self.after)),
        }

    def __iter__(self):
        yield self.before
        for _ in range(self.megabytes):
            piece = os.urandom(1_000_000)
            self.digest.update(piece)
            yield piece
        yield self.after


def audiobookshelf(url, containers):
    """Its first visitor makes the account and a library, and sends a book of 300 MB: it lies on the disk as it was sent, and
    no program on the way has kept it in its memory."""
    page, name = Page(), "a-long-book.m4b"

    def ask(path, form, **more):
        status, said = page.open(url.rstrip("/") + path, form, **more)
        if status != 200:
            raise RuntimeError(f"{path} answers {status}: {said[:300]}")
        return said

    ask("/init", {"newRoot[username]": "reader", "newRoot[password]": "a-long-password-0815"})
    token = json.loads(ask("/login", {"username": "reader", "password": "a-long-password-0815"}))["user"]["accessToken"]
    library = json.loads(ask("/api/libraries", {"name": "Books", "folders[0][fullPath]": "/audiobooks"}, Authorization=f"Bearer {token}"))
    file = LargeFile({"title": "A long book", "library": library["id"], "folder": library["folders"][0]["id"]}, name, UPLOAD_MB)
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        watched = pool.submit(drive.on_machine, "python3", "-c", GROWS, timeout=900)
        time.sleep(3)
        began = time.monotonic()
        try:
            ask("/api/upload", file, timeout=600, Authorization=f"Bearer {token}", **file.headers)
        finally:
            took = time.monotonic() - began
            drive.on_machine("touch", "/run/uploaded")
        grew = json.loads(watched.result())
    there = drive.on_machine("find", "/var/lib/oxarium-node/volumes", "-name", name, "-type", "f", "-exec", "sha256sum", "{}", "+", timeout=300)
    if there.split()[:1] != [file.digest.hexdigest()]:
        raise RuntimeError(f"the file of {UPLOAD_MB} MB did not arrive as it was sent: {there or 'it is not there'}")
    others = {name: mib for name, mib in grew.items() if not any(id in name for id in containers)}
    print("     while it was sent, by MiB: " + ", ".join(f"{name} {mib:+}" for name, mib in sorted(grew.items(), key=lambda g: -g[1]) if mib), flush=True)
    app = sum(grew.values()) - sum(others.values())
    if (most := max(others.pop("the server") - app, *others.values())) > KEEPS_MB:
        raise RuntimeError(f"{most} MiB of memory went for a file of {UPLOAD_MB} MB that was only passed on: {json.dumps(grew)}")
    return f"took a file of {UPLOAD_MB} MB in {took:.0f} s, memory of the server {grew['the server']:+} MiB"


# Apps that are asked for more than their page, before they get new containers.
MORE = {"audiobookshelf": audiobookshelf}


def signs_in(me, project, slug, url, again=False):
    """Signs in as a person does with what the store shows after the install, and looks that nothing opens without that
    (signin*.py). What it leaves in the app has to be there after an update. "ok", or what was not as it should be; None for an
    app that nobody has written this for. It fails no app: the mistake may be the checker's."""
    os.environ["SSL_CERT_FILE"] = os.environ["CA"]  # the checker trusts what the system trusts
    for path in sorted(pathlib.Path(__file__).resolve().parent.glob("signin*.py")):
        spec = importlib.util.spec_from_file_location(path.stem.replace("-", "_"), path)
        checker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checker)
        known = getattr(checker, slug.replace("-", "_"), None)
        if getattr(known, "__code__", None) is not None and known.__code__.co_varnames[:1] == ("me",):
            break
    else:
        return None
    login = me.call("GET", f"/v1/projects/{project['id']}/app")["login"] or {}
    checker.again, checker.BASE, said = again, "/".join(url.split("/")[:3]), io.StringIO()  # without the page's path
    try:
        with contextlib.redirect_stdout(said):
            known((login.get("user") or "", login.get("password") or ""))
    except (Exception, SystemExit) as error:  # noqa: BLE001 - it says what it saw until then
        checker.bad.append(f"{type(error).__name__} {error}")
    if not checker.bad:
        return "ok"
    lines = "\n".join(f"     {one[:300]}" for one in said.getvalue().splitlines()[-30:])
    wrong = f"{'after the update: ' if again else ''}{'; '.join(checker.bad)}"[:600]
    for secret in filter(None, (login.get("password"),)):
        lines, wrong = lines.replace(secret, "(the password)"), wrong.replace(secret, "(the password)")
    print(f"{slug}: its sign-in is not as it should be:\n{lines}", flush=True)
    return wrong


def line(r):
    mark = "ok  " if r["ok"] else "FAIL"
    if "test" in r:
        return f"{mark} {r['test']} ({r['seconds']} s){': ' + r['error'] if 'error' in r else ''}"
    if not r["ok"]:
        return f"{mark} {r['app']}: {r.get('error', '')}"
    took = f"{sum(r['took_mb'].values())} MiB ({', '.join(f'{name} {mib}' for name, mib in r['took_mb'].items())}), {r['memory_mb']} in its settings"
    sign_in = f"; sign-in: {r['sign_in']}" if r.get("sign_in") else ""
    return f"{mark} {r['app']}: {', '.join(r['pages'].values())}: {r['open_s']} s to its page, again in {r['again_s']} s, {took}{sign_in}"


def report(paths):
    rows = [json.loads(each) for path in paths for each in open(path)]
    # An app of which something was left has a second line.
    apps, tests = list({r["app"]: r for r in rows if "app" in r}.values()), [r for r in rows if "test" in r]
    rows = apps + tests
    if tests:
        print("### The whole server\n")
        for r in tests:
            more = {k: v for k, v in r.items() if k not in ("test", "ok", "error", "seconds")}
            print(f"- {'ok' if r['ok'] else '**FAIL**'}: {r['test']}, {r['seconds']} s {json.dumps(more) if more else ''}{' ' + r['error'] if 'error' in r else ''}")
        print()
    if apps:
        works, fails = sorted(r["app"] for r in apps if r["ok"]), sorted(r["app"] for r in apps if not r["ok"])
        print(f"### {len(works)} of {len(apps)} apps work\n")
        for what, slugs in (("Fail", fails), ("Work", works)):
            if slugs:
                print(f"{what}: `{' '.join(slugs)}`\n")
        print("| App | | Its page | From the click to its page | Update | Memory: took, in its settings | Download | Postgres | Notes |")
        print("| --- | --- | --- | ---: | ---: | ---: | ---: | --- | --- |")
        for r in sorted(apps, key=lambda r: (r["ok"], r["app"])):
            def cell(key, unit):
                return f"{r[key]} {unit}" if key in r else ""

            def plain(text):
                return text.replace("|", "\\|")

            memory = f"{r['memory_mb']} MiB" if "memory_mb" in r else ""
            if "took_mb" in r:
                took = sum(r["took_mb"].values())
                memory = f"{took}, {memory}" if took <= r["memory_mb"] * MORE_THAN_SAID else f"**{took}**, {memory}"
            pages = r.get("pages", {}).values()
            print(
                f"| {r['app']} | {'ok' if r['ok'] else '**FAIL** ' + plain(r.get('error', ''))} | {plain(', '.join(pages))} | {cell('open_s', 's')} |"
                f" {cell('again_s', 's')} | {memory} | {cell('download_mb', 'MB')} | {'shared' if r.get('shared_postgres') else ''} |"
                f" {', '.join(r.get('notes', []))} |"
            )
        for r in apps:
            for service, lines in r.get("last_words", {}).items():
                print(f"\n<details><summary>{r['app']}: the last lines of {service}</summary>\n\n```\n{chr(10).join(lines)}\n```\n\n</details>")
    return not rows or not all(r["ok"] for r in rows)


def main():
    what, *rest = sys.argv[1:] or ["help"]
    if what == "catalogue":
        return catalogue(*rest)
    if what == "shards":
        return shards(rest[0], int(rest[1]), rest[2:])
    if what == "report":
        return report(rest)
    steps = {
        "account": lambda: account(*rest),
        "run": lambda: run(rest[0], rest[1], rest[2:]),
        "together": lambda: together(*rest),
        "after": lambda: after(*rest),
    }
    if what not in steps:
        sys.exit(__doc__)
    names_lead_to_the_edge()
    return steps[what]()


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
