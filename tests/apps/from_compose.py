#!/usr/bin/env python3
"""A repository whose compose file builds its services, on the installed server, as its owner has it. For `git template` and
`git compose` of apps.sh (README.md beside this file). The voting app of `git compose` is the one without questions (compose.mjs).

    from_compose.py run STATE.json OUT.jsonl      FastAPI's full-stack template in the server's own Forgejo: its questions are answered,
                                                  somebody signs in, a push is live, and one that cannot run says why
    from_compose.py after STATE.json OUT.jsonl    after a restart of the machine: it is there with its data, and a push is live.
                                                  Then it is deleted, and nothing of it is left
    from_compose.py small STATE.json OUT.jsonl    on a server with 2 GB: a build that needs more memory than one gets there at first, and
                                                  the same template from its public address

env: as apps.py; GITHUB_REF_NAME, the branch of this repository that has large-build. The passwords are made here and never printed.
"""
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "one-server")]
import addons  # noqa: E402 - what may stand open nowhere
import apps  # noqa: E402 - the client of the store
import drive  # noqa: E402 - the gate's own client
import from_git  # noqa: E402 - projects from their repositories

# As it was on 21 December 2026. Whoever begins with it has a repository of their own.
TEMPLATE, COMMIT = "https://github.com/fastapi/full-stack-fastapi-template", "7578e890e346fad139e34ce8900fd6b72ef7ccb1"
FILE = "compose.yml"
SERVICES = {"proxy": (False, False), "db": (False, True), "adminer": (False, True), "backend": (True, True)}  # built, started
FIRST = "someone@example.com"
# Its own guide has people run this by hand, before the first start and after a change of the tables.
TABLES = [{"service": "backend", "command": "bash scripts/prestart.sh"}]
SAYS_NO_S = 10  # until everything is said that stands in the way
# One step of this build holds 900 MiB: more than the 784 of a build at first, less than what is free without another project.
OURS, LARGE, LARGE_SAYS = "https://github.com/oxarium/oxarium", "tests/apps/large-build", "Built with 900 MiB"

# What somebody finds in guides for Docker on a computer at home, and a service whose folder nobody has pushed.
NOT_HERE = """
    privileged: true
    network_mode: host
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock

  mail:
    build: ./mail
"""
NOT_ALLOWED = {"privileged", "host_network", "docker_socket", "dockerfile_missing"}


class Template(from_git.Project):
    """The project that runs it, and its first account."""

    def __init__(self, me, project, password):
        super().__init__(me, project)
        self.password = password

    def app(self):
        return self.me.call("GET", f"/v1/projects/{self.project['id']}/app")

    def url(self):
        return self.app()["web"][0]["url"].rstrip("/")

    def service(self, name):
        return next(s["service_id"] for s in self.services() if s["service_name"] == name)

    def title(self):
        status, page = apps.Page().open(self.url())
        found = re.search(r"<title>(.*?)</title>", page)
        if status != 200 or not found:
            raise RuntimeError(f"its page: {status} {page[:200]}")
        return found[1]

    def api(self, path, form=None, token=None):
        """(status, answer) of its own API."""
        more = {"Authorization": f"Bearer {token}"} if token else {}
        if token and form is not None:
            form, more = json.dumps(form).encode(), {**more, "Content_Type": "application/json"}
        status, said = apps.Page().open(f"{self.url()}/api/v1{path}", form, **more)
        try:
            return status, json.loads(said)
        except ValueError:
            raise RuntimeError(f"its API answers {path} with {status} {said[:300]}") from None

    def sign_in(self):
        status, said = self.api("/login/access-token", {"username": FIRST, "password": self.password})
        if status != 200:
            raise RuntimeError(f"nobody can sign in: {status} {said}")
        token = said["access_token"]
        status, me = self.api("/users/me", token=token)
        if status != 200 or me["email"] != FIRST or not me["is_superuser"]:
            raise RuntimeError(f"who signs in is {status} {me}")
        return token

    def write(self, word):
        status, said = self.api("/items/", {"title": word}, self.sign_in())
        if status != 200:
            raise RuntimeError(f"it takes no word: {status} {said}")

    def keeps(self, title, words, when):
        """Its page is that version, its first account signs in, and what was written is there."""
        status, said = self.api("/items/", token=self.sign_in())
        there = sorted(item["title"] for item in said["data"]) if status == 200 else said
        if self.title() != title or there != sorted(words):
            raise RuntimeError(f"{when} it is {self.title()!r} with {there}, and not {title!r} with {sorted(words)}")


def begun(folder):
    """A new repository's first files: the template's."""
    git = lambda *line: subprocess.run(["git", "-C", folder, *line], check=True, capture_output=True, timeout=300)  # noqa: E731
    os.makedirs(folder)
    git("init", "-q")
    git("fetch", "-q", "--depth", "1", TEMPLATE, COMMIT)
    git("checkout", "-q", "FETCH_HEAD")
    shutil.rmtree(os.path.join(folder, ".git"))


def titled(title):
    """Its page is built out of this file."""
    return {"frontend/index.html": lambda text: re.sub(r"<title>.*?</title>", f"<title>{title}</title>", text)}


def run(state_path, out_path):
    state = json.load(open(state_path))
    me, workspace, projects, began = apps.owner(state), state["workspace"], [], time.time()
    kept = state["compose"] = {"folder": os.path.abspath("template"), "forge_password": secrets.token_urlsafe(18), "words": [secrets.token_hex(8)]}
    kept["password"], words, them = secrets.token_urlsafe(18), kept["words"], {}
    addons.PASSWORDS.add(kept["password"])

    def step(what, fn):
        return apps.step(out_path, what, fn)

    def forgejo():
        them["forge"], took = from_git.own_forgejo(me, workspace, projects, kept["forge_password"])
        kept["forge"], kept["forge_project"] = them["forge"].url, projects[-1]
        begun(kept["folder"])
        them["code"] = them["forge"].repository("template", kept["folder"])
        them["code"].push("From the template")
        return took

    def asks():
        """The first deployment only looks: there are two apps in it, and a compose file that says how they belong together."""
        project = from_git.new_project(me, workspace, "Template", projects)
        them["project"] = project = Template(me, project.project, kept["password"])
        kept["project"] = project.project
        them["hook"] = project.link_own(them["forge"], "template", them["forge"].token())
        them["looked"] = ended = from_git.over(me, project.begin())
        choice = ended["choice"] or {"apps": [], "compose": None}
        found, file = sorted(one["name"] for one in choice["apps"]), choice["compose"] or {}
        services = {one["name"]: (one["built"], one["started"]) for one in file.get("services", [])}
        if (found, file.get("file"), services) != (["backend", "frontend"], FILE, SERVICES):
            raise RuntimeError(f"it is {ended['status']}: {ended['status_detail']}, with the apps {found} and {file}")
        check = me.call("POST", f"/v1/workspaces/{workspace}/apps/check", {"deployment_id": ended["id"]})
        made = sorted(one["name"] for one in check["questions"] if one["generated"])
        asked = sorted(one["name"] for one in check["questions"] if not one["generated"])
        # `changethis` stands in its repository, and everybody can read that.
        if check["errors"] or made != ["FIRST_SUPERUSER_PASSWORD", "POSTGRES_PASSWORD", "SECRET_KEY"]:
            raise RuntimeError(f"it makes {made}, asks {asked}, and says {check['errors']}")
        if check["release"] != TABLES:
            raise RuntimeError(f"before its services start it would run {check['release']}")
        return {"asks": asked, "makes": made, "notes": sorted({one["code"] for one in check["notes"]})}

    def answered():
        project, pressed = them["project"], time.monotonic()
        values = {"FIRST_SUPERUSER": FIRST, "FIRST_SUPERUSER_PASSWORD": kept["password"]}
        project.deploy(source={"type": "git", "compose_file": FILE, "values": values})
        page = apps.answers(project.url())
        live = round(time.monotonic() - pressed, 1)
        project.sign_in()
        if (status := project.api("/login/access-token", {"username": FIRST, "password": "changethis"})[0]) != 400:
            raise RuntimeError(f"whoever tries the password that stands in the repository gets {status}")
        project.write(words[0])
        them["title"] = project.title()
        project.keeps(them["title"], words, "at first")
        return {"live_s": live, "page": page, "mib": apps.watched(me, project.project)}

    def pushed():
        from_git.may_call(me, them["forge"], kept["forge_project"], them["hook"])
        them["forge"].calls("template", them["hook"])
        return live(them["project"], them["code"], "The second version", words)

    def not_here():
        project, code, before = them["project"], them["code"], them["project"].runs()
        them["file"] = open(os.path.join(code.folder, FILE)).read()
        sha = code.push("As at home", **{FILE: lambda text: text.replace("\nvolumes:\n", NOT_HERE + "\nvolumes:\n")})
        ended = from_git.over(me, project.of(sha))
        said = f"{ended['status']}: {ended['status_message']} {ended['status_detail']}"
        if (ended["status"], ended["status_message"]) != ("failed", "config_invalid"):
            raise RuntimeError(f"it is {said}")
        seconds = (apps.when(ended["finished_at"]) - apps.when(ended["started_at"])).total_seconds()
        check = me.call("POST", f"/v1/workspaces/{workspace}/apps/check", {"deployment_id": ended["id"]})
        if missing := NOT_ALLOWED - {one["code"] for one in check["errors"]}:
            raise RuntimeError(f"nothing is said of {sorted(missing)}: {check['errors']}")
        if ended["builds"] or project.runs() != before:
            raise RuntimeError(f"it has built {ended['builds']}, or what was live has started again")
        project.keeps("The second version", words, "after a push that cannot run here")
        if seconds > SAYS_NO_S:
            raise RuntimeError(f"it took {seconds} s to say so, not {SAYS_NO_S}")
        return {"said_s": round(seconds, 1), "why": ended["status_detail"], "errors": [one["message"] for one in check["errors"]]}

    def new_name():
        """A push cannot ask anybody, and what is live stays until somebody has answered."""
        project, code = them["project"], them["code"]
        name = "      PROJECT_NAME: ${PROJECT_NAME:?Variable not set}\n"
        sha = code.push("One more name", **{FILE: lambda _: them["file"].replace(name, name + "      SHOP: ${SHOP:?Variable not set}\n")})
        ended = from_git.over(me, project.of(sha))
        wants = [one["key"] for one in (ended["needs"] or {"variables": []})["variables"]]
        if (ended["status"], ended["status_message"], wants) != ("failed", "config_invalid", ["SHOP"]):
            raise RuntimeError(f"it is {ended['status']}: {ended['status_message']} {ended['status_detail']}, and wants {wants}")
        project.keeps("The second version", words, "after a push that wants to know something")
        project.deploy(source={"type": "git", "values": {"SHOP": "Ours"}})
        if (said := project.run("printenv SHOP", project.service("backend")).strip()) != "Ours":
            raise RuntimeError(f"its answer is {said}")
        project.keeps("The second version", words, "after the answer")
        return {"why": ended["status_detail"]}

    def back():
        """The version before, and this one again. Neither is built again, and the data stays as it is."""
        project, code = them["project"], them["code"]
        live(project, code, "The third version", words)
        serving = next(d["id"] for d in project.deployments() if d["status"] == "ready")
        began = time.monotonic()
        for to, title in (({}, "The second version"), ({"deployment_id": serving}, "The third version")):
            made = me.call("POST", f"/v1/environments/{project.environment}/rollback", to)
            apps.deployed(me, made["id"])
            project.keeps(title, words, "after a rollback")
        return {"both_s": round(time.monotonic() - began, 1)}

    def nobody_was_ended():
        if ended := apps.ended_for_memory(began):
            raise RuntimeError(f"the kernel has ended {', '.join(ended)}")

    ok = step("FastAPI's template in the server's own Forgejo", forgejo)
    ok = ok and step("its compose file is one of the answers, with what it asks", asks)
    ok = ok and step("its questions are answered, and somebody signs in", answered)
    if ok and (ok := step("a push builds it again and is live, with its data", pushed)):
        ok &= step("a push that no server allows says all of it at once, and nothing is built", not_here)
        ok &= step("a push with a new name waits for its value, and what is live stays", new_name)
        ok &= step("back to the version before, and forth", back)
    ok &= step("neither its passwords nor the token are in the server's logs, or open in its database", addons.none_is_kept_open)
    ok &= step("nobody was ended for memory meanwhile", nobody_was_ended)
    with open(state_path, "w") as f:
        json.dump(state, f)
    return not ok


def live(project, code, title, words):
    began = time.monotonic()
    sha = code.push(title, **titled(title))
    deployment = project.of(sha)
    apps.deployed(project.me, deployment["id"])
    project.keeps(title, words, "after a push")
    return {"live_s": round(time.monotonic() - began, 1)}


def after(state_path, out_path):
    state = json.load(open(state_path))
    kept = state["compose"]
    if "project" not in kept:
        return True
    me, words = apps.owner(state), kept["words"]
    project, forge = Template(me, kept["project"], kept["password"]), from_git.Forge(kept["forge"], kept["forge_password"])

    def back():
        apps.answers(project.url())
        project.keeps(project.title(), words, "after a restart")

    def pushed():
        apps.answers(forge.url)
        return live(project, from_git.Code(kept["folder"], forge), "After a restart", words)

    def deleted():
        (containers, disks), url, result = apps.ids_of(me, project.project), project.url(), {"ok": True}
        apps.remove(me, project.project)
        more = apps.nothing_is_left([(result, containers, disks, [url])])
        if more or not result["ok"]:
            raise RuntimeError(f"{more or ''} {result.get('error', '')}".strip())

    ok = apps.step(out_path, "after a restart of the server it is there with its data", back)
    ok &= apps.step(out_path, "after a restart of the server a push is live", pushed)
    ok &= apps.step(out_path, "it is deleted with everything it had", deleted)
    return not ok


def small(state_path, out_path):
    state = json.load(open(state_path))
    me, projects = apps.owner(state), []

    def builds_had(deployment):
        """MiB of memory that each of its builds had, as its log says."""
        had, more = [], ""
        while True:
            page = me.call("GET", f"/v1/deployments/{deployment}/logs?direction=forward&limit=1000{more}")
            had += [int(found[1]) for one in page["data"] if (found := re.search(r": (\d+) MiB of memory for this build$", one["line"]))]
            if not page["next_cursor"]:
                return had
            more = f"&cursor={urllib.parse.quote(page['next_cursor'], safe='')}"

    def again():
        project = from_git.new_project(me, state["workspace"], "Large", projects)
        project.link(url=OURS, production_branch=os.environ["GITHUB_REF_NAME"])
        me.call("POST", f"/v1/projects/{project.project['id']}/services", {"name": "web", "kind": "web", "root": LARGE})
        pressed = time.monotonic()
        ready = project.deploy()
        page = apps.answers(project.url())
        live = round(time.monotonic() - pressed, 1)
        # The last lines come a moment later than its end.
        had = drive.wait("a second build in its log", lambda: len(had := builds_had(ready["id"])) > 1 and had, 240, 5)
        if len(had) != 2 or had[1] <= had[0] or LARGE_SAYS not in page:
            raise RuntimeError(f"its builds had {had} MiB of memory, and its page is {page}")
        apps.remove(me, projects.pop())
        return {"live_s": live, "page": page, "builds_had_mib": had}

    def installed():
        project = Template(me, from_git.new_project(me, state["workspace"], "Small", projects).project, secrets.token_urlsafe(18))
        addons.PASSWORDS.add(project.password)
        project.link(url=TEMPLATE)
        code = {"type": "git", "sha": COMMIT}
        from_git.over(me, project.begin(source=code))
        pressed = time.monotonic()
        values = {"FIRST_SUPERUSER": FIRST, "FIRST_SUPERUSER_PASSWORD": project.password}
        ready = project.deploy(source={**code, "compose_file": FILE, "values": values})
        page = apps.answers(project.url())
        live = round(time.monotonic() - pressed, 1)
        project.sign_in()
        # Its page needs about as much as a build gets at first: sometimes there is one build, sometimes two.
        had = drive.wait("its build in its log", lambda: builds_had(ready["id"]), 240, 5)
        return {"live_s": live, "page": page, "builds_had_mib": had, "mib": apps.watched(me, project.project)}

    ok = apps.step(out_path, "a build runs out of memory, begins once more with all that is free, and is live", again)
    ok &= apps.step(out_path, "FastAPI's template on 2 GB is live, and somebody signs in", installed)
    for project in projects:
        apps.remove(me, project)
    return not ok


if __name__ == "__main__":
    apps.names_lead_to_the_edge()
    sys.exit(1 if {"run": run, "after": after, "small": small}[sys.argv[1]](*sys.argv[2:]) else 0)
