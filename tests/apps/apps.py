#!/usr/bin/env python3
"""Installs apps of the catalogue on the installed server as a person does it, one click each, and looks whether they
work: the API side of apps.sh (README.md beside this file).

    apps.py account STATE.json                   the admin's second factor, which the server asks for before it creates anything
    apps.py shards CATALOG.json RUNNERS [APP…]   the apps in as many groups, their downloads about equal: a matrix as JSON
    apps.py run STATE.json OUT.jsonl APP…        each app: checked, installed, opened, installed over itself, opened
                                                 again, deleted, before the next one comes
    apps.py together STATE.json OUT.jsonl        what a whole server has to do: an update that loads for a long time, WordPress
                                                 with its content over an update, five apps on one Postgres, a
                                                 docker-compose.yml from a README
    apps.py after STATE.json OUT.jsonl           after a restart of the machine: what `together` left running answers
    apps.py report OUT.jsonl …                   the table, in Markdown; exit 1 when something failed

env: as tests/one-server/drive.py (DOMAIN, CONSOLE, CA, ADMIN_EMAIL, ADMIN_PASSWORD_FILE), and EDGE, the address that
every name of the server leads to. An app's passwords are made by the server and never printed.
"""
import contextlib
import html
import http.cookiejar
import json
import os
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "one-server"))
import drive  # noqa: E402 - the gate's own client

READY_S = 900  # an install loads the images first
ANSWER_S = 180  # from "ready" to a page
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

    def open(self, url, form=None, timeout=30):
        """(status, text) of the page; (0, why) while nothing answers."""
        data = None if form is None else urllib.parse.urlencode(form).encode()
        try:
            with self.opener.open(urllib.request.Request(url, data=data, headers={"User-Agent": drive.BROWSER}), timeout=timeout) as r:
                return r.status, r.read(2_000_000).decode(errors="replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read(20_000).decode(errors="replace")
        except (OSError, ValueError) as e:
            return 0, str(e)


def answers(url, seconds=ANSWER_S):
    """Seconds until the page is there. One that wants a password is there too."""
    began, status, said = time.monotonic(), 0, ""
    while time.monotonic() - began < seconds:
        status, said = Page().open(url)
        if 200 <= status < 400 or status in (401, 403):
            return round(time.monotonic() - began, 1)
        time.sleep(1)
    raise RuntimeError(f"{url} does not answer within {seconds} s: {status} {' '.join(said.split())[:200]}")


def deployed(me, deployment, seconds=READY_S):
    """Seconds until the deployment runs."""
    began = time.monotonic()

    def over():
        d = me.call("GET", f"/v1/deployments/{deployment}")
        if d["status"] in ("failed", "canceled", "superseded"):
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
    app = me.call("GET", f"/v1/projects/{project['id']}/app")
    urls = [w["url"] for w in app["web"]]
    if not urls or None in urls:
        raise RuntimeError("the app has no address")
    for url in urls:
        answers(url)
    return len(urls)


def update(me, project, change=None):
    """To the newest version, or the same again when it is that, or to a changed file: the seconds until it runs."""
    return deployed(me, me.call("POST", f"/v1/projects/{project['id']}/app/update", change or {})["deployment_id"])


def remove(me, project):
    """Wants a recent sign-in, and one app can take longer than that lasts."""
    delete = lambda: me.call("DELETE", f"/v1/projects/{project['id']}", {"confirm_name": project["name"]})  # noqa: E731
    try:
        delete()
    except RuntimeError as error:
        if "recent_sign_in_required" not in f"{error}":
            raise
        me.call("POST", "/v1/auth/confirm", {"code": drive.totp(me.secret)})
        delete()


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


def run(state_path, out_path, slugs):
    state = json.load(open(state_path))
    me, workspace, bad = owner(state), state["workspace"], 0
    drive.wait("the catalogue", lambda: {a["slug"] for a in me.call("GET", "/v1/apps")["data"]} >= set(slugs), seconds=180)
    for slug in slugs:
        result, projects = {"app": slug, "ok": False}, []
        try:
            app = me.call("GET", f"/v1/apps/{slug}")
            result["name"], result["memory_mb"] = app["name"], app["memory_mb"]
            result["room"] = room(me, workspace, slug)
            result["asked"] = questions(app)
            result |= install(me, workspace, {"slug": slug, "values": result["asked"]}, app["name"], projects)
            # The same again over itself: new containers on the same disks and the same database.
            result["again_s"] = update(me, projects[0])
            open_pages(me, projects[0])
            result["ok"] = True
        except Exception as error:  # noqa: BLE001 - written down, the next app comes
            result["error"] = " ".join(f"{error}".split())[:1500]
            bad += 1
        finally:
            for project in projects:
                try:
                    remove(me, project)
                except Exception as error:  # noqa: BLE001
                    result |= {"ok": False, "error": f"{result.get('error', '')} not deleted: {error}".strip()[:1500]}
        with open(out_path, "a") as f:
            f.write(json.dumps(result) + "\n")
        print(line(result), flush=True)
    return bad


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
        f'iifname != "lo" tcp sport 443 limit rate over {SLOW_LINE} burst 1 mbytes counter drop; }} }}',
    )
    try:
        if SLOW_LINE not in drive.on_machine("nft", "list", "table", "inet", "slow_line"):
            raise RuntimeError("the machine's line could not be slowed down")
        yield
    finally:
        drive.on_machine("nft", "delete", "table", "inet", "slow_line")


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


# ---------------------------------------------------------------- groups and the report


def shards(catalog, runners, wanted):
    apps = {a["slug"]: a for a in json.load(open(catalog))["apps"]}
    unknown = [w for w in wanted if w not in apps]
    if unknown:
        sys.exit(f"not in the catalogue: {', '.join(unknown)}")

    def weight(slug):  # a download, and what starting takes
        return sum(i.get("bytes") or 0 for i in apps[slug]["images"].values()) + 200_000_000

    groups = [[] for _ in range(min(runners, len(wanted or apps)))]
    for slug in sorted(wanted or apps, key=weight, reverse=True):
        min(groups, key=lambda g: sum(map(weight, g))).append(slug)
    print(json.dumps([{"name": str(i + 1), "apps": " ".join(sorted(g))} for i, g in enumerate(groups)]))


def line(r):
    mark = "ok  " if r["ok"] else "FAIL"
    if "test" in r:
        return f"{mark} {r['test']} ({r['seconds']} s){': ' + r['error'] if 'error' in r else ''}"
    said = f"{r['open_s']} s to its page, again in {r['again_s']} s" if r["ok"] else r.get("error", "")
    return f"{mark} {r['app']}: {said}"


def report(paths):
    rows = [json.loads(each) for path in paths for each in open(path)]
    apps, tests = [r for r in rows if "app" in r], [r for r in rows if "test" in r]
    if tests:
        print("### The whole server\n")
        for r in tests:
            more = {k: v for k, v in r.items() if k not in ("test", "ok", "error", "seconds")}
            print(f"- {'ok' if r['ok'] else '**FAIL**'}: {r['test']}, {r['seconds']} s {json.dumps(more) if more else ''}{' ' + r['error'] if 'error' in r else ''}")
        print()
    if apps:
        print(f"### {sum(r['ok'] for r in apps)} of {len(apps)} apps work\n")
        print("| App | | From the click to its page | Update | Download | Postgres | Notes |\n| --- | --- | ---: | ---: | ---: | --- | --- |")
        for r in sorted(apps, key=lambda r: r["app"]):
            def cell(key, unit):
                return f"{r[key]} {unit}" if key in r else ""
            said = r.get("error", "").replace("|", "\\|")
            postgres = {True: "shared", False: ""}[bool(r.get("shared_postgres"))]
            print(
                f"| {r.get('name', r['app'])} | {'ok' if r['ok'] else '**FAIL** ' + said} | {cell('open_s', 's')} | {cell('again_s', 's')} |"
                f" {cell('download_mb', 'MB')} | {postgres} | {', '.join(r.get('notes', []))} |"
            )
    return not rows or not all(r["ok"] for r in rows)


def main():
    what, *rest = sys.argv[1:] or ["help"]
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
