#!/usr/bin/env python3
"""Projects from their Git repositories on the installed server, as their owner has them: an address is typed in, the server
builds what is there, and a push does it again. The part `git` of apps.sh (README.md beside this file).

    from_git.py run STATE.json OUT.jsonl      a public repository; then a private one in the server's own Forgejo, from the store:
                                              linked with a token, pushed to, and taken back to a backup of its disk;
                                              and one of three apps, of which two are chosen
    from_git.py after STATE.json OUT.jsonl    after a restart of the machine: the project is there with its data, and a push is live.
                                              Then it is deleted, and nothing of it is left

On a server that is too small to build, `run` looks only whether it says so.

env: as apps.py, and MEMORY_MB. The server's certificate is its own, and at first its names are in no DNS, as at home, where they often
lead there from the outside only. Tokens are made here and never printed.
"""
import base64
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "one-server")]
import addons  # noqa: E402 - a project with code of its own
import apps  # noqa: E402 - the client of the store
import backups  # noqa: E402 - the backups of its disks
import drive  # noqa: E402 - the gate's own client

# Our template for Next.js without its Dockerfile, so that the server finds out by itself what it is.
PUBLIC, BRANCH, TITLE = "https://github.com/oxarium/node", "try/next-app", "Next.js on Oxarium"
LIVE_S = 300  # from the address to the page
BUILDS_MB = 1800  # with less memory a server builds nothing
STARTS_S = 60  # from a push to its deployment
FORGES_NAME_SERVER = "10.0.2.3"  # QEMU's, which asks the runner and so knows its /etc/hosts
# As its documentation says: it calls no private address, and trusts no certificate that only its server knows.
WEBHOOKS = "[webhook]\\nALLOWED_HOST_LIST = private\\nSKIP_TLS_VERIFY = true"
WHO = "someone"
# A branch that starts the code in another way, with a worker beside it.
OF_A_BRANCH = """[services.web]
kind = "web"
start = "env APP_URL=as-the-branch-says flask run --host 0.0.0.0 --port $PORT"

[services.clock]
kind = "worker"
start = "python -c 'import time; time.sleep(86400)'"
"""


class Forge:
    """The server's own Forgejo, as the one person who uses it."""

    def __init__(self, url, password):
        self.url, self.password, self.host = url.rstrip("/"), password, urllib.parse.urlsplit(url).hostname
        self.basic = "Basic " + base64.b64encode(f"{WHO}:{password}".encode()).decode()

    def register(self):
        """The first who does it is its admin."""
        browser = apps.Page()
        status, page = browser.open(f"{self.url}/user/sign_up")
        hidden = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', page))
        form = {**hidden, "user_name": WHO, "email": "someone@example.com", "password": self.password, "retype": self.password}
        status, page = browser.open(f"{self.url}/user/sign_up", form)
        if status != 200:
            raise RuntimeError(f"nobody can register: {status} {' '.join(re.sub('<[^>]+>', ' ', page).split())[:300]}")

    def call(self, path, body):
        status, said = apps.Page().open(
            f"{self.url}/api/v1{path}", json.dumps(body).encode(), Content_Type="application/json", Authorization=self.basic
        )
        if status != 201:
            raise RuntimeError(f"Forgejo answers {path} with {status} {said[:300]}")
        return json.loads(said)

    def repository(self, name, folder):
        """A private one for the project in this folder, which nobody has pushed yet."""
        self.call("/user/repos", {"name": name, "private": True, "default_branch": "main"})
        code = Code(folder, self)
        code.git("init", "-q", "-b", "main")
        code.git("remote", "add", "origin", f"{self.url}/{WHO}/{name}.git")
        return code

    def token(self):
        """One that may read its repositories and nothing else."""
        made = self.call(f"/users/{WHO}/tokens", {"name": "Oxarium", "scopes": ["read:repository"]})["sha1"]
        addons.PASSWORDS.add(made)
        return made

    def calls(self, name, hook):
        """What its owner pastes into the settings of a repository: the address that every push is told to."""
        config = {"url": hook["url"], "content_type": "json", "secret": hook["secret"]}
        self.call(f"/repos/{WHO}/{name}/hooks", {"type": "forgejo", "active": True, "events": ["push"], "config": config})


class Code:
    """The project's folder, where its owner writes. It is pushed to `forge`."""

    def __init__(self, folder, forge):
        self.folder, self.forge = folder, forge

    def git(self, *args):
        edge = f"http.curloptResolve={self.forge.host}:443:{os.environ['EDGE']}"
        settings = ("user.name=Someone", "user.email=someone@example.com", edge, f"http.extraHeader=Authorization: {self.forge.basic}")
        line = ["git", "-C", self.folder, *(word for one in settings for word in ("-c", one)), *args]
        env = {**os.environ, "GIT_SSL_CAINFO": os.environ["CA"], "GIT_TERMINAL_PROMPT": "0"}
        done = subprocess.run(line, capture_output=True, text=True, env=env, timeout=120)
        if done.returncode:
            raise RuntimeError(f"git {args[0]}: {done.stderr.strip()[:500]}")
        return done.stdout.strip()

    def push(self, message, branch="main", **files):
        """One more commit, with these files (`app_py` is app.py), on that branch. Which one it is."""
        for name, change in files.items():
            path = os.path.join(self.folder, name.replace("_", "."))
            with open(path) as f:
                text = f.read()
            with open(path, "w") as f:
                f.write(change(text))
        self.git("add", "--all")
        self.git("commit", "-q", "-m", message)
        self.git("push", "-q", "origin", f"HEAD:refs/heads/{branch}")
        return self.git("rev-parse", "HEAD")


def titled(title):
    return lambda text: re.sub(r'(?m)^TITLE = .*$', f"TITLE = {json.dumps(title)}", text)


class Project(addons.Shop):
    """A project whose code comes from a repository."""

    def link(self, **repository):
        return self.me.call("PUT", f"/v1/projects/{self.project['id']}/repository", {"provider": "git", **repository})

    def linked(self):
        return self.me.call("GET", f"/v1/projects/{self.project['id']}/repository")

    def link_own(self, forge, name, token):
        """The private one in the server's own Forgejo. What it wants to be told of a push, and with which secret."""
        link = self.link(url=f"{forge.url}/{WHO}/{name}", auth="token", username=WHO, token=token)
        addons.PASSWORDS.add(link["webhook_secret"])
        return {"url": link["git"]["webhook"]["url"], "secret": link["webhook_secret"]}

    def begin(self, **more):
        return self.me.call("POST", f"/v1/environments/{self.environment}/deployments", {"source": {"type": "git"}, **more})

    def deploy(self, **more):
        made = self.begin(**more)
        apps.deployed(self.me, made["id"])
        return self.me.call("GET", f"/v1/deployments/{made['id']}")

    def deployments(self):
        return self.me.call("GET", f"/v1/environments/{self.environment}/deployments")["data"]

    def of(self, sha):
        """The deployment that a push of this commit has started by itself."""
        def there():
            return next((d for d in self.deployments() if (d["git"] or {}).get("sha") == sha), None)

        found = drive.wait(f"a deployment of {sha[:7]}", there, STARTS_S, 0.5)
        if found["trigger"] != "git_push":
            raise RuntimeError(f"what has started the deployment of {sha[:7]} is {found['trigger']}")
        return found

    def url(self):
        """Without a question to its code, which may be another one than addons.py's."""
        return self.services()[0]["url"]

    def says(self):
        status, said = apps.Page().open(self.url())
        if status != 200:
            raise RuntimeError(f"its page: {status} {said[:300]}")
        return json.loads(said)

    def keeps(self, title, words, when):
        if (there := self.says()) != (wanted := {"title": title, "notes": words, "address": self.url()}):
            raise RuntimeError(f"{when} its page says {there}, and not {wanted}")

    def write(self, word):
        status, said = apps.Page().open(self.url(), {"text": word})
        if status != 200:
            raise RuntimeError(f"it takes no word: {status} {said[:300]}")


def over(me, deployment, seconds=600):
    """The deployment once it has ended, whichever way."""
    def there():
        now = me.call("GET", f"/v1/deployments/{deployment['id']}")
        return now["status"] in ("failed", "ready") and now

    return drive.wait("its end", there, seconds, 1)


def new_project(me, workspace, name, projects):
    projects.append(me.call("POST", f"/v1/workspaces/{workspace}/projects", {"name": name}))
    return Project(me, projects[-1])


def too_small(me, workspace):
    """It says so before anybody has made a repository ready for it."""
    meta = me.call("GET", "/v1/meta")
    if "git" in meta["features"] or meta["cannot_build"] != "too_small":
        raise RuntimeError(f"it says {meta['cannot_build']}, and offers {meta['features']}")
    try:
        new_project(me, workspace, "Too small", []).link(url=PUBLIC)
    except drive.Refused as refused:
        if refused.status == 409 and "takes 2 GB of memory" in f"{refused}":
            return
        raise
    raise RuntimeError("it takes a repository that it cannot build")


def public_one(me, workspace, projects):
    """Nothing but its address, and the branch, which is not the usual one here."""
    began = time.monotonic()
    project = new_project(me, workspace, "Public", projects)
    project.link(url=PUBLIC, production_branch=BRANCH)
    project.deploy()
    page = apps.answers(project.url())
    seconds = round(time.monotonic() - began, 1)
    if TITLE not in page:
        raise RuntimeError(f"its page is {page}")
    if seconds > LIVE_S:
        raise RuntimeError(f"it took {seconds} s from the address to the page, not {LIVE_S}")
    return {"live_s": seconds, "page": page}


def names_lead_here(*names):
    """From now on a DNS knows them: the runner's, through its own list."""
    lines = "".join(f"{os.environ['EDGE']} {name}\n" for name in names)
    subprocess.run(["sudo", "tee", "-a", "/etc/hosts"], input=lines, text=True, check=True, stdout=subprocess.DEVNULL)


def own_forgejo(me, workspace, projects, password):
    """The server's own, from the store, with its one person. Its page, and how long it took."""
    # Its containers ask the name server that is in the settings when they start.
    drive.on_machine("sh", "-c", f"echo OXARIUM_NODE_INSTANCE_DNS={FORGES_NAME_SERVER} >> /etc/oxarium/node.env && systemctl restart oxarium-node")
    apps.catalogue_is_there(me)
    seen = apps.install(me, workspace, {"slug": "forgejo"}, "Forgejo", projects)
    forge = Forge(apps.address(me, projects[-1]), password)
    forge.register()
    return forge, {name: seen[name] for name in ("ready_s", "open_s")}


def may_call(me, forge, project, hook):
    """Forgejo may call the server that it runs on: its owner has given the names to a DNS, and has written it down in Forgejo's settings."""
    names_lead_here(urllib.parse.urlsplit(hook["url"]).hostname, forge.host)
    its = addons.Shop(me, project)
    service = next(s["service_id"] for s in its.services() if s["service_name"] == "forgejo")
    its.run(f"printf '\\n{WEBHOOKS}\\n' >> /data/gitea/conf/app.ini", service)
    its.restart()
    apps.answers(forge.url)


def run(state_path, out_path):
    state = json.load(open(state_path))
    me, workspace, projects, began = apps.owner(state), state["workspace"], [], time.time()
    if int(os.environ["MEMORY_MB"]) < BUILDS_MB:
        return not apps.step(out_path, "a server with too little memory says that it builds nothing", lambda: too_small(me, workspace))
    ok = apps.step(out_path, "a public repository: from its address to its page", lambda: public_one(me, workspace, projects))
    ok &= private(state, me, workspace, out_path, projects)

    def nobody_was_ended():
        if ended := apps.ended_for_memory(began):
            raise RuntimeError(f"the kernel has ended {', '.join(ended)}")

    ok &= apps.step(out_path, "nobody was ended for memory meanwhile", nobody_was_ended)
    with open(state_path, "w") as f:
        json.dump(state, f)
    return not ok


def private(state, me, workspace, out_path, projects):
    """A private repository on the same server: what its owner does with it on the first day."""
    kept = state["git"] = {"folder": os.path.abspath("notes"), "password": secrets.token_urlsafe(18), "words": [secrets.token_hex(8)]}
    words, them = kept["words"], {}

    def step(what, fn):
        return apps.step(out_path, what, fn)

    def forgejo():
        them["forge"], took = own_forgejo(me, workspace, projects, kept["password"])
        kept["forge"], kept["forge_project"] = them["forge"].url, projects[-1]
        shutil.copytree(os.path.join(HERE, "notes"), kept["folder"])
        them["code"] = them["forge"].repository("notes", kept["folder"])
        them["first"] = them["code"].push("Some words in a file")
        them["token"] = them["forge"].token()
        return took

    def first():
        began = time.monotonic()
        them["project"] = project = new_project(me, workspace, "Notes", projects)
        kept["project"] = project.project
        them["hook"] = project.link_own(them["forge"], "notes", them["token"])
        made = project.deploy()
        project.keeps("The first version", [], "at first")
        seconds = round(time.monotonic() - began, 1)
        if made["git"]["sha"] != them["first"] or made["git"]["message"] != "Some words in a file":
            raise RuntimeError(f"it has deployed {made['git']}, and not {them['first']}")
        if (branch := project.linked()["production_branch"]) != "main":
            raise RuntimeError(f"it calls the repository's own branch {branch}")
        if made["choice"] or made["source"].get("compose_file"):
            raise RuntimeError(f"there is one app in it, and a file for developing that nobody asked for: {made['choice']} {made['source']}")
        disks = [(one["service_name"], one["path"], one["made"]) for one in made["needs"]["disks"]]
        if disks != [("web", "/data", True)]:
            raise RuntimeError(f"its data lies in a file, and it has made these disks: {made['needs']['disks']}")
        project.write(words[0])
        if seconds > LIVE_S:
            raise RuntimeError(f"it took {seconds} s from the address to the page, not {LIVE_S}")
        return {"live_s": seconds}

    def hook():
        """What its owner pastes into Forgejo, once."""
        may_call(me, them["forge"], kept["forge_project"], them["hook"])
        them["forge"].calls("notes", them["hook"])
        status, _ = apps.Page().open(them["hook"]["url"], b'{"ref": "refs/heads/main"}', Content_Type="application/json")
        if status != 401:
            raise RuntimeError(f"somebody without the secret gets {status}")

    def pushed():
        return live(them["project"], them["code"], "The second version", words)

    def broken():
        project, code, before = them["project"], them["code"], them["project"].runs()
        sha = code.push("A package that nobody has", requirements_txt=lambda text: text + "no-such-package-of-oxarium==1\n")
        ended = over(me, project.of(sha))
        project.keeps("The second version", words, "after a push that cannot be built")
        again = project.runs() != before
        # What comes after this goes on from here, whatever was wrong until now.
        repaired = live(project, code, "The third version", words, requirements_txt=lambda text: text.replace("no-such-package-of-oxarium==1\n", ""))
        why = f"{ended['status']}: {ended['status_message']} {ended['status_detail']}"
        if (ended["status"], ended["status_message"]) != ("failed", "build_failed") or "no-such-package-of-oxarium was not found" not in why:
            raise RuntimeError(f"it is {why}")
        if again:
            raise RuntimeError("what was live has started again")
        return {**repaired, "why": ended["status_detail"]}

    def unwell():
        """It is built and does not run: once it ends at its start, and twice it listens where nobody asks."""
        project, code, said = them["project"], them["code"], []
        file, last_words = os.path.join(code.folder, "Procfile"), "The shop has no key"
        # So that nobody reads its port before it runs.
        at = "import http.server as h; h.HTTPServer({}, h.SimpleHTTPRequestHandler).serve_forever()"
        inside = "port 8080 is open only inside the app (127.0.0.1): it has to listen on 0.0.0.0"
        for message, start, why in (
            ("Ends at its start", f"""python -c "raise SystemExit('{last_words}')\"""", "exited with code 1"),
            ("Has a port of its own", f"""python -c "{at.format(('', 3000))}\"""", "nothing listens on port 8080, but on 3000"),
            ("Listens for itself alone", f"""python -c "{at.format(('127.0.0.1', 8080))}\"""", inside),
        ):
            with open(file, "w") as f:
                f.write(f"web: {start}\n")
            ended = over(me, project.of(code.push(message)))
            said.append(f"{ended['status']}: {ended['status_message']} {ended['status_detail']}")
            if (ended["status"], ended["status_message"]) != ("failed", "unhealthy") or why not in said[-1]:
                raise RuntimeError(f"{message}: it is {said[-1]}")
            if why.startswith("exited"):
                log = f"/v1/deployments/{ended['id']}/logs?direction=backward&limit=100"
                printed = lambda: any(last_words in line["line"] for line in me.call("GET", log)["data"])  # noqa: E731
                drive.wait("what it has printed in the deployment's log", printed, 120, 1)
            # It has a disk, so that the one before had to end first.
            apps.answers(project.url())
            project.keeps("The third version", words, f"after a push that {message.lower()}")
        os.remove(file)
        return {**live(project, code, "The third version", words), "why": said}

    def another_branch():
        project, code, before = them["project"], them["code"], len(them["project"].deployments())
        code.push("Not ready", "wip", app_py=titled("Not ready"))
        drive.wait("the message", lambda: project.linked()["git"]["webhook"]["last_result"] == "ignored", STARTS_S, 1)
        code.git("reset", "-q", "--hard", "HEAD~1")
        if (now := len(project.deployments())) != before:
            raise RuntimeError(f"it has started {now - before} deployments")
        project.keeps("The third version", words, "after a push to another branch")

    def back():
        project = them["project"]
        its = backups.App(me, project.project, project.url())
        made = its.back_up()
        if made["state"] != "done":
            raise RuntimeError(f"the backup: {made}")
        project.write("after-the-backup")
        answer = me.call("POST", f"{its.path}/restore", {"backup_id": made["id"], "version": "now"})
        seconds = apps.deployed(me, answer["deployment_id"])
        project.keeps("The third version", words, "after it went back to its backup")
        return {"stood_still_ms": made["stood_still_ms"], "back_s": seconds}

    def of_a_branch():
        """What the `oxarium.toml` of a branch says counts for its preview. Production is built and started as before."""
        project, code = them["project"], them["code"]
        with open(os.path.join(code.folder, "oxarium.toml"), "w") as f:
            f.write(OF_A_BRANCH)
        code.push("A worker, and another start", "clock", app_py=titled("With a clock"))
        code.git("reset", "-q", "--hard", "HEAD~1")
        made = project.deploy(source={"type": "git", "branch": "clock"}, preview={"branch": "clock"})
        preview = Project(me, project.project, made["environment_id"])
        its = {service["service_name"]: service["url"] for service in preview.services()}

        def page():
            status, said = apps.Page().open(its["web"])
            return json.loads(said) if status == 200 else None

        # Its address is new: the router hears of it a few milliseconds after the deployment is ready.
        said = drive.wait("the page of the preview", page, 5, 0.1)
        if set(its) != {"clock", "web"} or said != {"title": "With a clock", "notes": [], "address": "as-the-branch-says"}:
            raise RuntimeError(f"the preview runs {sorted(its)}, and its page says {said}")
        project.keeps("The third version", words, "beside a preview with an oxarium.toml")
        ids = {id for id, _ in preview.runs()}
        me.call("DELETE", f"/v1/environments/{preview.environment}")
        drive.wait("nothing of the preview is left", lambda: not apps.left_over(ids), 2 * apps.GONE_S, 3)
        pushed = live(project, code, "The fourth version", words)
        if (runs := [service["service_name"] for service in project.services()]) != ["web"]:
            raise RuntimeError(f"production runs {runs} after a preview with an oxarium.toml")
        return pushed

    def several():
        """Nothing in the repository says which of its apps run: two are chosen, the third follows, and a push builds all of them."""
        forge, folder = them["forge"], kept["folder"] + "-several"
        apps.remove(me, projects[0])  # the public one has done its part, and these need its room
        shutil.copytree(os.path.join(HERE, "several"), folder)
        code = forge.repository("several", folder)
        code.push("Three apps")
        project = new_project(me, workspace, "Several", projects)
        tells = project.link_own(forge, "several", them["token"])

        ended = over(me, project.begin())
        found = [(one["name"], one["kind"], one["root"]) for one in (ended["choice"] or {"apps": []})["apps"]]
        if found != [("docs", "web", "apps/docs"), ("queue", "worker", "apps/queue"), ("web", "web", "apps/web")]:
            raise RuntimeError(f"it is {ended['status']}: {ended['status_detail']}, and there is to choose from {found}")

        def run(version, *names):
            services = {one["service_name"]: one for one in project.services()}
            if sorted(services) != sorted(names):
                raise RuntimeError(f"its services are {sorted(services)}, and not {sorted(names)}")
            for name in ("docs", "web"):
                apps.answers(services[name]["url"])
                said = json.loads(apps.Page().open(services[name]["url"])[1])
                if said != {"app": name, "version": version}:
                    raise RuntimeError(f"{name} says {said}")

        def worked(version):
            """A line is in the console's logs a minute or two after it was printed."""
            queue = next(one for one in project.services() if one["service_name"] == "queue")
            log = f"/v1/environments/{project.environment}/logs?service_id={queue['service_id']}&limit=100"
            printed = lambda: any(line["line"] == f"the queue has version {version}" for line in me.call("GET", log)["data"])  # noqa: E731
            drive.wait(f"the work of the queue, version {version}, in its log", printed, 240, 1)

        began = time.monotonic()
        project.deploy(apps=["web", "docs"])
        run(1, "docs", "web")
        chosen = round(time.monotonic() - began, 1)
        project.deploy(apps=["queue"])
        run(1, "docs", "queue", "web")
        worked(1)
        # Not earlier: Forgejo tells a hook of the push that came a moment before it too.
        forge.calls("several", tells)
        began = time.monotonic()
        sha = code.push("What all of them share", **{"packages/words/index.js": lambda text: text.replace("1", "2")})
        apps.deployed(me, project.of(sha)["id"])
        run(2, "docs", "queue", "web")
        pushed = round(time.monotonic() - began, 1)
        worked(2)

        # One of them is not wanted any more. It runs, and one step takes it away.
        docs = next(one for one in project.services() if one["service_name"] == "docs")
        ran = {instance["id"] for instance in docs["instances"]}
        if not ran or not apps.left_over(ran):
            raise RuntimeError(f"docs has the containers {sorted(ran)}, and nothing of them is on the machine")
        asked = {"confirm_name": "docs", "everywhere": True}
        apps.confirmed(me, lambda: me.call("DELETE", f"/v1/services/{docs['service_id']}", asked))
        drive.wait("the address of what was deleted leads nowhere", lambda: apps.Page().open(docs["url"])[0] == 404, 30, 0.5)
        drive.wait("nothing of what was deleted is left", lambda: not apps.left_over(ran), 2 * apps.GONE_S, 3)
        sha = code.push("Without the documents", **{"packages/words/index.js": lambda text: text.replace("2", "3")})
        apps.deployed(me, project.of(sha)["id"])
        services = {one["service_name"]: one for one in project.services()}
        said = json.loads(apps.Page().open(services["web"]["url"])[1])
        if sorted(services) != ["queue", "web"] or said != {"app": "web", "version": 3}:
            raise RuntimeError(f"after docs was deleted, {sorted(services)} run, and web says {said}")
        return {"two_live_s": chosen, "pushed_live_s": pushed}

    ok = step("a private repository in the server's own Forgejo", forgejo)
    ok = ok and step("its address and a token: from there to its page, with a disk for its data", first)
    ok = ok and step("one address to call: Forgejo has it, and nobody can use it without its secret", hook)
    if ok and (ok := step("a push is live, and the data is there", pushed)):
        ok = step("a push that cannot be built says why, and what is live stays", broken)
        ok &= step("a push that does not start says why, and what was live comes back", unwell)
        ok &= step("a push to another branch starts nothing", another_branch)
        ok &= step("back to a backup of its disk", back)
        ok &= step("the oxarium.toml of a branch counts for its preview, and not for production", of_a_branch)
        ok &= step("three apps in one repository: two are chosen, the third follows, a push builds them all, and one goes again", several)
    if addons.PASSWORDS:
        ok &= step("neither the token nor the secret is in the server's logs, or open in its database", addons.none_is_kept_open)
    return ok


def live(project, code, title, words, **files):
    """A push of its next version, and how long until its page is that."""
    began = time.monotonic()
    sha = code.push(title, app_py=titled(title), **files)
    deployment = project.of(sha)
    started = round(time.monotonic() - began, 1)
    apps.deployed(project.me, deployment["id"])
    project.keeps(title, words, "after a push")
    return {"started_s": started, "live_s": round(time.monotonic() - began, 1)}


def after(state_path, out_path):
    state = json.load(open(state_path))
    kept = state["git"]
    if "project" not in kept:
        return True
    me, words = apps.owner(state), kept["words"]
    project, forge = Project(me, kept["project"]), Forge(kept["forge"], kept["password"])

    def back():
        apps.answers(project.url())
        if (there := project.says()["notes"]) != words:
            raise RuntimeError(f"it has {there}, and not {words}")

    def pushed():
        apps.answers(forge.url)
        return live(project, Code(kept["folder"], forge), "After a restart", words)

    def deleted():
        containers, disks = {id for id, _ in project.runs()}, me.call("GET", f"/v1/environments/{project.environment}/disks")["data"]
        url, result = project.url(), {"ok": True}
        apps.remove(me, project.project)
        more = apps.nothing_is_left([(result, containers, {disk["id"] for disk in disks}, [url])])
        if more or not result["ok"] or len(disks) != 1:
            raise RuntimeError(f"{more or ''} {result.get('error', '')} It had {len(disks)} disks.".strip())

    ok = apps.step(out_path, "after a restart of the server the project is there with its data", back)
    ok &= apps.step(out_path, "after a restart of the server a push is live", pushed)
    ok &= apps.step(out_path, "a project that is deleted takes its disk with it", deleted)
    return not ok


if __name__ == "__main__":
    apps.names_lead_to_the_edge()
    sys.exit(1 if {"run": run, "after": after}[sys.argv[1]](*sys.argv[2:]) else 0)
