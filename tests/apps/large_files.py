#!/usr/bin/env python3
"""A look at large files on a server with 2 GB: apps that may use 256 MiB and are sent 300 MiB, and what our own services
do when much is written fast.

    large_files.py STATE.json OUT.jsonl COMPOSE_DIR [AGENT]

COMPOSE_DIR: a checkout of oxarium/apps. AGENT: another oxarium-node, which takes the place of the installed one half way.
"""
import base64
import http.client
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "one-server")]
import apps  # noqa: E402 - the client of the store
import drive  # noqa: E402 - the gate's own client

LARGE_MB, LIMIT, ROUNDS = 300, "256m", 5
PASSWORD = "Kept-And-Long-2026"
MIB = 1 << 20


def on_server(script, timeout=1200):
    return drive.on_machine("sh", "-c", script, timeout=timeout)


def killed(since):
    """Whom the kernel has ended since then for memory: by unit or container."""
    lines = drive.on_machine("journalctl", "--no-pager", "-k", "-o", "cat", "--since", f"@{since:.0f}").splitlines()
    out = {}
    for found in filter(None, (re.search(r"oom-kill:.*oom_memcg=([^,]+)", line) for line in lines)):
        name = found[1].split("/")
        name = next((part for part in name if part.endswith(".service") or part.startswith(("i-", "h-"))), found[1])
        out[name] = out.get(name, 0) + 1
    return out


class Out:
    def __init__(self, path):
        self.path = path

    def say(self, **line):
        with open(self.path, "a") as f:
            f.write(json.dumps(line) + "\n")
        print("look: " + json.dumps(line), flush=True)


def basic(user, password):
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()}


class App:
    """One of the two, installed from its own file with a limit for the service that people use."""

    def __init__(self, me, workspace, slug, folder):
        compose = open(f"{folder}/apps/{slug}/docker-compose.yml").read()
        settings = json.load(open(f"{folder}/apps/{slug}/oxarium.json"))
        settings.pop("$schema", None)
        # The first image is that of the service that people use.
        compose = re.sub(r"^(    image: .*)$", rf"\1\n    mem_limit: {LIMIT}", compose, count=1, flags=re.M)
        values = {"ADMIN_USER": "admin"} if slug == "nextcloud" else {}
        self.me, self.slug, self.compose, self.settings, projects = me, slug, compose, settings, []
        made = apps.install(me, workspace, {"compose": compose, "settings": settings, "values": values}, slug.title(), projects)
        self.project, self.url = projects[0], next(iter(made["pages"]))
        login = me.call("GET", f"/v1/projects/{self.project['id']}/app")["login"] or {}
        self.user, self.password = (login.get("user") or "someone", login.get("password") or PASSWORD)
        self.host = urllib.parse.urlsplit(self.url).hostname

    def ask(self, method, path, body=None, headers=None, timeout=900):
        c = http.client.HTTPSConnection(self.host, 443, timeout=timeout, context=drive.tls())
        try:
            c.request(method, path, body=body, headers=headers or {})
            r = c.getresponse()
            return r.status, r.read(1 << 20).decode(errors="replace"), dict(r.getheaders())
        finally:
            c.close()

    def ready(self):
        """Its account, and for Forgejo a release that files can be attached to."""
        drive.wait("its page", lambda: self.ask("GET", "/status.php" if self.slug == "nextcloud" else "/api/healthz")[0] == 200, 300, 3)
        if self.slug == "nextcloud":
            drive.wait("its install", lambda: '"installed":true' in self.ask("GET", "/status.php")[1].replace(" ", ""), 600, 3)
            return
        page = apps.Page()
        _, said = page.open(self.url.rstrip("/") + "/user/sign_up")
        fields = dict(re.findall(r'<input[^>]*type="hidden"[^>]*name="([^"]+)"[^>]*value="([^"]*)"', said))
        status, said = page.open(
            self.url.rstrip("/") + "/user/sign_up",
            {**fields, "user_name": self.user, "email": "someone@example.com", "password": self.password, "retype": self.password},
        )
        who = {**basic(self.user, self.password), "Content-Type": "application/json"}
        api = "/api/v1"
        status, said, _ = self.ask("POST", f"{api}/user/repos", json.dumps({"name": "large", "auto_init": True}), who)
        if status != 201:
            raise RuntimeError(f"no repository: {status} {said[:300]}")
        status, said, _ = self.ask("POST", f"{api}/repos/{self.user}/large/releases", json.dumps({"tag_name": "v1", "name": "v1"}), who)
        if status != 201:
            raise RuntimeError(f"no release: {status} {said[:300]}")
        self.release = json.loads(said)["id"]

    def upload(self, name):
        """Sends a file as its clients do: over WebDAV, or as a form."""
        who = basic(self.user, self.password)
        piece = os.urandom(1_000_000)
        parts = (piece for _ in range(LARGE_MB))
        if self.slug == "nextcloud":
            size = {"Content-Length": str(LARGE_MB * 1_000_000)}
            return self.ask("PUT", f"/remote.php/dav/files/{self.user}/{name}", parts, {**who, **size})[:2]
        mark = "a-form-with-a-large-file"
        before = f'--{mark}\r\nContent-Disposition: form-data; name="attachment"; filename="{name}"\r\nContent-Type: application/zip\r\n\r\n'.encode()
        after = f"\r\n--{mark}--\r\n".encode()

        def body():
            yield before
            yield from parts
            yield after

        size = {"Content-Length": str(len(before) + LARGE_MB * 1_000_000 + len(after)), "Content-Type": f"multipart/form-data; boundary={mark}"}
        return self.ask("POST", f"/api/v1/repos/{self.user}/large/releases/{self.release}/assets?name={name}", body(), {**who, **size})[:2]

    def services(self):
        path = f"/v1/environments/{apps.environment_of(self.me, self.project)}/services"
        return {s["service_name"]: s for s in self.me.call("GET", path)["data"]}

    def restarts(self):
        return sum(i["restarts"] for s in self.services().values() for i in s["instances"])

    def try_uploads(self, out, way):
        for n in range(ROUNDS):
            before, began = self.restarts(), time.time()
            peak = Peak([i["id"] for s in self.services().values() for i in s["instances"]])
            try:
                status, said = self.upload(f"{way.split()[0]}-{n}.zip")
            except (OSError, http.client.HTTPException) as error:
                status, said = 0, f"{type(error).__name__} {error}"
            took = time.time() - began
            time.sleep(4)
            seen = peak.over()
            out.say(
                what=f"upload {self.slug}", way=way, n=n, status=status, seconds=round(took, 1), killed=killed(began),
                restarts=self.restarts() - before, memory=seen, said="" if status in (200, 201, 204) else said[:200],
            )
            drive.wait("its page again", lambda: self.ask("GET", "/")[0] in (200, 302, 303), 300, 2)


WATCH = """
import glob, json, os, sys, time
ids, out = sys.argv[1:], {}
stop = "/run/look-over"
while not os.path.exists(stop):
    for folder in glob.glob("/sys/fs/cgroup/oxarium/i-*"):
        if any(id in folder for id in ids):
            try:
                now = int(open(folder + "/memory.current").read()) >> 20
            except OSError:
                continue
            of = out.setdefault(os.path.basename(folder)[:12], [0, open(folder + "/memory.max").read().strip(), open(folder + "/memory.high").read().strip()])
            of[0] = max(of[0], now)
    time.sleep(0.05)
os.remove(stop)
print(json.dumps(out))
"""


class Peak(threading.Thread):
    """The most memory that each of these containers has at a time, and its limits."""

    def __init__(self, ids):
        super().__init__(daemon=True)
        self.ids, self.said = ids, ""
        on_server("rm -f /run/look-over")
        self.start()

    def run(self):
        self.said = drive.on_machine("python3", "-c", WATCH, *self.ids, timeout=1200)

    def over(self):
        on_server("touch /run/look-over")
        self.join(30)
        return json.loads(self.said or "{}")


# Pushes a layer as `docker push` does, on the server itself: nothing is faster than that.
PUSH = r"""
import hashlib, http.client, os, sys, time, urllib.parse
token, repository, mib, seed = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
piece = bytearray(os.urandom(1 << 20))
piece[:16] = seed.encode().ljust(16)[:16]
digest = hashlib.sha256()
for _ in range(mib):
    digest.update(piece)
c = http.client.HTTPConnection("127.0.0.1", 5050, timeout=600)
def ask(method, path, body=None, **headers):
    c.request(method, path, body=body, headers={"Authorization": "Bearer " + token, **{k.replace("_", "-"): v for k, v in headers.items()}})
    r = c.getresponse()
    said = r.read()
    return r.status, said, r.getheader("Location") or ""
def below(url):
    u = urllib.parse.urlsplit(url)
    return u.path + ("?" + u.query if u.query else "")
try:
    status, said, where = ask("POST", f"/v2/{repository}/blobs/uploads/", Content_Length="0")
    if status != 202:
        sys.exit(f"no upload: {status} {said[:200]}")
    began = time.monotonic()
    status, said, where = ask("PATCH", below(where), (piece for _ in range(mib)), Content_Length=str(mib << 20), Content_Type="application/octet-stream")
    if status != 202:
        sys.exit(f"no layer: {status} {said[:200]}")
    where = below(where)
    status, said, _ = ask("PUT", where + ("&" if "?" in where else "?") + "digest=sha256%3A" + digest.hexdigest(), Content_Length="0")
    print(f"{status} {mib / (time.monotonic() - began):.0f} MiB/s")
except (OSError, http.client.HTTPException) as error:
    print(f"BROKEN {type(error).__name__} {error}")
"""


def registry_token(me, workspace):
    """A project's repository, and what may be pushed to it with."""
    import registry  # the gate's test of the registry, beside drive.py

    project = me.call("POST", f"/v1/workspaces/{workspace}/projects", {"name": "Layers"})
    secret = me.call("POST", f"/v1/workspaces/{workspace}/tokens", {
        "name": "layers", "scopes": ["deployments:write", "deployments:read", "projects:read"], "project_id": project["id"], "expires_in_days": 1})["token"]
    repository = f"{project['ref']}/web"

    def token():
        status, raw, _ = registry.token_service(repository, "pull,push", secret)
        if status != 200:
            raise RuntimeError(f"no token for the registry: {status}")
        return json.loads(raw)["token"]

    return repository, token


def layers(out, way, repository, token):
    for n in range(ROUNDS):
        began = time.time()
        said = drive.on_machine("python3", "-c", PUSH, token(), repository, "1000", f"{way}-{n}", timeout=900)
        out.say(what="a layer of 1000 MiB into the registry", way=way, n=n, said=said, seconds=round(time.time() - began, 1), killed=killed(began))
        time.sleep(3)


def platform_backups(out, way):
    for n in range(3):
        began = time.time()
        on_server("systemctl start oxarium-platform-backup.service; true", timeout=1800)
        said = on_server("systemctl show oxarium-platform-backup.service -p Result -p ExecMainStatus -p MemoryPeak | paste -sd' '")
        out.say(what="a backup of the platform's own database with 640 MB in it", way=way, n=n, said=said, seconds=round(time.time() - began, 1), killed=killed(began))


def disk_backup(out, way, app):
    """A backup of the disks of an app with the files that it was sent, and back."""
    path = f"/v1/projects/{app.project['id']}/app"
    began = time.time()
    known = {b["id"] for b in app.me.call("GET", f"{path}/backups")["data"]}
    app.me.call("POST", f"{path}/backups")

    def done():
        new = [b for b in app.me.call("GET", f"{path}/backups")["data"] if b["id"] not in known]
        return new[0] if new and new[0]["state"] in ("done", "failed") else None

    made = drive.wait("the backup", done, 1200, 2)
    out.say(what="a backup of the disks of Nextcloud", way=way, status=made["state"], bytes=made["bytes"], why=made["problem_detail"], seconds=round(time.time() - began, 1), killed=killed(began))
    began = time.time()
    deployment = app.me.call("POST", f"{path}/restore", {"backup_id": made["id"], "version": "now"})["deployment_id"]
    try:
        apps.deployed(app.me, deployment, 1200)
        said = "ready"
    except RuntimeError as error:
        said = f"{error}"[:300]
    out.say(what="its disks from that backup", way=way, status=said, seconds=round(time.time() - began, 1), killed=killed(began))


# 640 MB that nothing makes smaller.
FILL = """cd / && sudo -u postgres psql -XqAt -v ON_ERROR_STOP=1 -d oxarium <<'SQL'
CREATE TABLE IF NOT EXISTS look (part bytea);
ALTER TABLE look ALTER part SET STORAGE EXTERNAL;
INSERT INTO look SELECT decode(string_agg(md5(random()::text || i::text), ''), 'hex')
  FROM generate_series(1, 40000) n, generate_series(1, 1024) i GROUP BY n;
ALTER TABLE look OWNER TO oxarium_owner;
SQL
"""
HELD = {"oxarium-registry.service": (128, 136), "oxarium-storage.service": (128, 136), "oxarium-platform-backup.service": (96, 102)}


def attempt(out, what, fn, *args):
    try:
        fn(*args)
    except Exception as error:  # noqa: BLE001 - written down, the next part comes
        out.say(what=what, error=f"{type(error).__name__} {error}"[:600])


def main():
    state_path, out_path, folder, *agent = sys.argv[1:]
    apps.names_lead_to_the_edge()
    state, out = json.load(open(state_path)), Out(out_path)
    me, workspace = apps.owner(state), state["workspace"]
    out.say(what="the server", said=on_server("uname -r; free -m | sed -n 2p; nproc; sysctl -n vm.dirty_ratio vm.dirty_background_ratio | paste -sd' '"))
    there = []
    for slug in ("nextcloud", "forgejo"):
        def begin(slug=slug):
            app = App(me, workspace, slug, folder)
            app.ready()
            there.append(app)
            app.try_uploads(out, "0.1.1")
        attempt(out, slug, begin)

    def ours():
        repository, token = registry_token(me, workspace)
        on_server(FILL, timeout=1800)
        for way in ("today", "held"):
            if way == "held":
                for unit, (high, most) in HELD.items():
                    on_server(f"systemctl set-property --runtime {unit} MemoryHigh={high}M MemoryMax={most}M; systemctl stop {unit}")
            attempt(out, "registry", layers, out, way, repository, token)
            attempt(out, "platform backup", platform_backups, out, way)
            for app in there[:1]:
                attempt(out, "disks", disk_backup, out, way, app)

    attempt(out, "our own services", ours)
    if agent:
        before = {app.slug: app.restarts() for app in there}
        with open(agent[0], "rb") as f:
            import subprocess
            subprocess.run(["ssh", "-i", os.environ["SSH_KEY"], "-p", "2222", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                            "-o", "LogLevel=ERROR", "debian@127.0.0.1", "sudo tee /usr/local/bin/oxarium-node.new >/dev/null"], stdin=f, check=True)
        out.say(what="another agent", said=on_server(
            "chmod 0755 /usr/local/bin/oxarium-node.new && mv /usr/local/bin/oxarium-node.new $(readlink -f /usr/local/bin/oxarium-node) && "
            "systemctl restart oxarium-node && sleep 15 && systemctl is-active oxarium-node"))
        for app in there:
            attempt(out, app.slug, app.try_uploads, out, "next agent, the same container")
            attempt(out, app.slug, apps.update, me, app.project)
            attempt(out, app.slug, app.try_uploads, out, "next agent, a new container")
        out.say(what="restarts when the agent changed", said={app.slug: app.restarts() - before[app.slug] for app in there})


if __name__ == "__main__":
    main()
