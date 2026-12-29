#!/usr/bin/env python3
"""Projects of the usual frameworks with a Postgres of their own, from their Git repositories, on the installed server. Their tables
are made by a command before the release, or by the app itself at its start. The part `frameworks` of apps.sh (README.md beside
this file).

    frameworks.py STATE.json OUT.jsonl PROJECTS NAME…    each of them, one after the other: its first version, a second one while
                                                         somebody looks at its page, and a restart. Then it is deleted

PROJECTS is what frameworks.sh has made: NAME is a project's folder, NAME.json says which page it has and what stands there.
With `grows`, how many MiB it needs in the end: it is ready before it has them.
env: as apps.py. What a deployment has said that failed goes to frameworks-NAME.log beside OUT.jsonl.
"""
import json
import os
import secrets
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "one-server")]
import apps  # noqa: E402 - the client of the store
import drive  # noqa: E402 - the gate's own client
import from_git  # noqa: E402 - a project whose code comes from a repository

VISITORS = 4  # each asks again as soon as it has read
PAUSE_S = 0.3
# Whoever makes them, they belong to one: so that the next version may change them too. Rails has some beside its own.
OWNERS = """SELECT pg_get_userbyid(c.relowner), count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE c.relkind IN ('r', 'p') AND n.nspname IN ('public', 'drizzle', 'cache', 'queue', 'cable') GROUP BY 1 ORDER BY 1"""


class Visitors:
    """People who look at a page while something happens to it."""

    def __init__(self, url, text):
        self.url, self.text, self.asked, self.longest, self.wrong, self.over = url, text, 0, 0.0, [], threading.Event()
        self.threads = [threading.Thread(target=self.looks, daemon=True) for _ in range(VISITORS)]

    def looks(self):
        while not self.over.is_set():
            began = time.monotonic()
            status, said = apps.Page().open(self.url)
            self.asked, self.longest = self.asked + 1, max(self.longest, time.monotonic() - began)
            if status != 200 or self.text not in said:
                self.wrong.append(f"{status} {' '.join(said.split())[:200]}")
            time.sleep(PAUSE_S)

    def __enter__(self):
        for thread in self.threads:
            thread.start()
        return self

    def __exit__(self, *_):
        self.over.set()
        for thread in self.threads:
            thread.join(60)


def why(project, log):
    """The last lines of its newest deployment, for whoever repairs it. All of them go to a file."""
    newest, lines, until = project.deployments()[0]["id"], [], time.monotonic() + 90
    while time.monotonic() < until:  # what a container has said last arrives up to a minute or two after its end
        time.sleep(8)
        said = project.me.call("GET", f"/v1/deployments/{newest}/logs?direction=backward&limit=400")["data"]
        had, lines = lines, [one["line"] for one in reversed(said)]
        if had and lines == had and time.monotonic() > until - 60:
            break
    with open(log, "a") as f:
        f.write("\n".join([f"== deployment {newest}", *lines, ""]))
    return " | ".join(line.strip()[:200] for line in lines[-9:] if line.strip())


def one(me, workspace, forge, token, folder, name, out_path, projects):
    with open(os.path.join(folder, f"{name}.json")) as f:
        its = json.load(f)
    them, log = {}, os.path.join(os.path.dirname(out_path), f"frameworks-{name}.log")
    pages = [line.split(" ", 2) for line in its["also"] if not line.startswith("POST:")]
    pages = [(its["path"], "200", its["text"])] + [(page + [""])[:3] for page in pages]
    # Whoever looks at it goes where it leads, and has to find something there.
    pages = [(path, "200", "") if status.startswith("3") else (path, status, words) for path, status, words in pages]

    def deploys(project):
        try:
            return project.deploy()
        except RuntimeError as error:
            raise RuntimeError(f"{error} | {why(project, log)}") from None

    def has_mib():
        """The memory of its service: more than at first where a version has run out of it."""
        services = me.call("GET", f"/v1/environments/{them['project'].environment}/services")["data"]
        return next(s for s in services if s["service_name"] == "web")["resources"]["memory_bytes"] >> 20

    def shows():
        project = them["project"]
        base = project.url().rstrip("/")
        apps.answers(base + its["path"])
        for path, status, words in pages:
            got, said = apps.Page().open(base + path)
            if f"{got}" != status or words not in said:
                raise RuntimeError(f"{path} is {got} {' '.join(said.split())[:300]}, and not {status} {words}")

    def database():
        return me.call("GET", f"/v1/environments/{them['project'].environment}/database")

    def first():
        code = them["code"] = from_git.Code(os.path.join(folder, name), forge)
        forge.call("/user/repos", {"name": name, "private": True, "default_branch": "main"})
        code.git("init", "-q", "-b", "main")
        code.git("remote", "add", "origin", f"{forge.url}/{from_git.WHO}/{name}.git")
        code.push("The first version")
        project = them["project"] = from_git.new_project(me, workspace, name, projects)
        project.link(url=f"{forge.url}/{from_git.WHO}/{name}", auth="token", username=from_git.WHO, token=token)
        began = time.monotonic()
        made = deploys(project)
        live_s = round(time.monotonic() - began, 1)
        if its["grows"]:
            drive.wait(f"{name} with {its['grows']} MiB", lambda: has_mib() == its["grows"], 180)
        shows()
        owners = me.call("POST", f"/v1/databases/{database()['id']}/query", {"sql": OWNERS, "read_only": True})["rows"]
        if [str(owner) for owner, _ in owners] != ["migration"]:
            raise RuntimeError(f"its tables belong to {owners}")
        its_command = (made["release_command"] or {}).get("command")
        return {"live_s": live_s, "before": its_command, "tables": int(owners[0][1]), "has_mib": has_mib()}

    def second():
        project, code = them["project"], them["code"]
        with open(os.path.join(code.folder, "README.md"), "a") as f:
            f.write("\nA second version.\n")
        code.push("The second version")
        with Visitors(project.url().rstrip("/") + its["path"], its["text"]) as visitors:
            began = time.monotonic()
            deploys(project)
            live_s = round(time.monotonic() - began, 1)
            time.sleep(5)
        shows()
        if visitors.wrong:
            raise RuntimeError(f"{len(visitors.wrong)} of {visitors.asked} visits had another page: {visitors.wrong[0]}")
        return {"live_s": live_s, "visits": visitors.asked, "longest_ms": round(visitors.longest * 1000), "has_mib": has_mib()}

    def again():
        them["project"].restart()
        shows()

    def gone():
        its_own = database()
        path = f"/v1/databases/{its_own['id']}"
        apps.confirmed(me, lambda: me.call("DELETE", path, {"confirm_name": its_own["ref"]}))
        apps.remove(me, them["project"].project)

    ok = apps.step(out_path, f"{name}: from its repository to its page, with tables in a Postgres of its own", first)
    ok = ok and apps.step(out_path, f"{name}: a second version while somebody looks at its page", second)
    ok = ok and apps.step(out_path, f"{name}: a restart", again)
    if "project" in them:
        try:
            gone()  # the next one needs the memory
        except RuntimeError as error:
            print(f"{name} is not deleted: {error}", flush=True)
    return ok


def run(state_path, out_path, folder, *names):
    state = json.load(open(state_path))
    me, workspace, projects, began, them = apps.owner(state), state["workspace"], [], time.time(), {}

    def forgejo():
        asks = f"echo OXARIUM_NODE_INSTANCE_DNS={from_git.FORGES_NAME_SERVER} >> /etc/oxarium/node.env && systemctl restart oxarium-node"
        drive.on_machine("sh", "-c", asks)
        apps.catalogue_is_there(me)
        apps.install(me, workspace, {"slug": "forgejo"}, "Forgejo", projects)
        them["forge"] = forge = from_git.Forge(apps.address(me, projects[-1]), secrets.token_urlsafe(18))
        forge.register()
        may = {"name": "Oxarium", "scopes": ["read:repository"]}
        them["token"] = forge.call(f"/users/{from_git.WHO}/tokens", may)["sha1"]

    def nobody_was_ended():
        if ended := apps.ended_for_memory(began):
            raise RuntimeError(f"the kernel has ended {', '.join(ended)}")

    if not apps.step(out_path, "the server's own Forgejo, for the repositories", forgejo):
        return 1
    ok = True
    for name in names:
        ok &= one(me, workspace, them["forge"], them["token"], folder, name, out_path, projects)
    ok &= apps.step(out_path, "nobody was ended for memory meanwhile", nobody_was_ended)
    return not ok


if __name__ == "__main__":
    apps.names_lead_to_the_edge()
    sys.exit(1 if run(*sys.argv[1:]) else 0)
