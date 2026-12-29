#!/usr/bin/env python3
"""Everything of the catalogue that can be added to a project (Redis, MySQL and others), added to one on the installed server as a
person does it, and used by the project's own code (client/): the part `addons` of apps.sh (README.md beside this file).

    addons.py run STATE.json OUT.jsonl      each of them alone; then two of them beside the code of a project, over all that
                                            happens to a project
    addons.py after STATE.json OUT.jsonl    after a restart of the machine: the two are back with their content. Then the project
                                            is deleted, and nothing of any of them is left

env: as apps.py, and CLIENT_IMAGE, the project's own code as the machine loads it. A password is made by the server and never
printed.
"""
import contextlib
import json
import os
import secrets
import sys
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "one-server")]
import apps  # noqa: E402 - the client of the store
import drive  # noqa: E402 - the gate's own client

CONFIG = '[services.web]\nkind = "web"\nport = 8080\n'
RUNS_S = {"redis": 15}  # from the click until it runs, its image loaded
FINDS_S = 60  # until the project's code finds one that has a new container
DOTS = "••••••••"  # what stands for a password
# True in a container of the project's code when its own names for Redis and MySQL lead to them.
LEAD_THERE = '[ "$CACHE_URL" = "redis://default:$CACHE_PASSWORD@$CACHE_HOST:6379" ] && [ "$DATABASE_URL" = "$MYSQL_URL" ]'
CHANGED = "after its settings were changed"
PASSWORDS = set()  # of all that was added, as `passwords` has seen them
# What the server's own services have logged, and all that the control plane keeps.
LOGGED = "journalctl --no-pager -o cat -u 'oxarium-*' -u 'postgresql@*' -u containerd; cat /var/log/oxarium-node/*.log 2>/dev/null || true"
KEPT = "cd / && sudo -u postgres pg_dump --data-only oxarium"
# What its own program says in its container once the first other answer of a list is its answer.
SAYS = {
    "redis": ("redis-cli config get maxmemory", 64 << 20),
    "valkey": ("valkey-cli config get maxmemory", 64 << 20),
    "mysql": ('mysql -u app -p"$MYSQL_PASSWORD" -Ne "SELECT @@innodb_buffer_pool_size"', 64 << 20),
    "mariadb": ('mariadb -u app -p"$MARIADB_PASSWORD" -Ne "SELECT @@innodb_buffer_pool_size"', 64 << 20),
    "mongodb": (
        'mongosh --quiet -u app -p "$MONGO_INITDB_ROOT_PASSWORD" --eval "db.serverStatus().wiredTiger.cache[\'maximum bytes configured\']"',
        512 << 20,
    ),
}


def ask_code(url, path, seconds=FINDS_S, **asked):
    """What the project's own code answers. It is asked again for a while: the other side may be starting."""
    began = time.monotonic()
    while True:
        status, said = apps.Page().open(f"{url}{path}?{urllib.parse.urlencode(asked)}", timeout=60)
        if status == 200:
            return json.loads(said)
        if time.monotonic() - began > seconds:
            raise RuntimeError(f"the project's code does not reach {asked.get('what') or asked}: {status} {said[:300]}")
        time.sleep(1)


class Shop:
    """A project with code of its own, as its owner has it."""

    def __init__(self, me, project, environment=None):
        self.me, self.project = me, project
        self.environment = environment or apps.environment_of(me, project)

    def deploy(self, **more):
        """Its code, once more or for a branch."""
        source = {"type": "images", "images": {"web": os.environ["CLIENT_IMAGE"]}, "config": CONFIG}
        made = self.me.call("POST", f"/v1/environments/{self.environment}/deployments", {"source": source, **more})
        apps.deployed(self.me, made["id"])
        return made

    def services(self, addon=None):
        """Those of its own code, or of something that was added to it."""
        all_of_them = self.me.call("GET", f"/v1/environments/{self.environment}/services")["data"]
        return [s for s in all_of_them if (s.get("addon") or {}).get("id") == addon]

    def url(self):
        url = self.services()[0]["url"]
        ask_code(url, "/", 300)
        return url

    def runs(self, addon=None):
        """Its containers, and how often each has started: twice the same means that nothing of it has stopped in between."""
        return {(i["id"], i["restarts"]) for s in self.services(addon) for i in s["instances"]}

    def restart(self):
        """New containers for its own code, with the variables of now."""
        before = {id for id, _ in self.runs()}
        self.me.call("POST", f"/v1/environments/{self.environment}/restart", {})

        def over():
            services = self.services()
            now = {i["id"] for s in services for i in s["instances"]}
            # Where the memory is full, a new one sleeps until somebody asks for its page.
            there = all(s["status"] in ("running", "sleeping") and not s["config_stale"] for s in services)
            return now and not now & before and there

        drive.wait("the restart of the project's code", over, 300, 1)

    def run(self, line, service=None):
        """What a line for a shell prints in a container of a service: of its own code, when none is said."""
        path = f"/v1/environments/{self.environment}/services/{service or self.services()[0]['service_id']}/commands"
        said = self.me.call("POST", path, {"command": ["sh", "-c", line], "wait_s": 25})
        while said["state"] in ("waiting", "running"):
            said = self.me.call("GET", f"{path}/{said['id']}?wait_s=25")
        if said["exit_code"] != 0:
            raise RuntimeError(f"a command in its container: {said['problem'] or said['exit_code']} {said['stderr'][-300:]}")
        return said["stdout"]

    def names_lead_there(self, when):
        try:
            self.run(LEAD_THERE)
        except RuntimeError as err:
            raise RuntimeError(f"{when} the names that the project's code has for Redis and MySQL do not lead to them: {err}") from None

    def add(self, slug, **more):
        addon = self.me.call("POST", f"/v1/environments/{self.environment}/addons", {"slug": slug, **more})
        return Added(self, addon)


class Added:
    """Something that was added to a project."""

    def __init__(self, shop, addon):
        self.shop, self.me, self.id, self.path, self.first = shop, shop.me, addon["id"], f"/v1/addons/{addon['id']}", addon
        # What a variable of the catalogue is called in this project, when it is something else.
        self.asked = {"what": addon["slug"], **{name: key for name, key in calls_them(addon["variables"]).items() if name != key}}

    def starts(self, answer=None):
        """Seconds until what was asked for runs."""
        return apps.deployed(self.me, (answer or self.first)["latest_deployment"]["id"])

    def now(self):
        return self.me.call("GET", self.path)

    def words(self, url=None):
        return ask_code(url or self.shop.url(), "/read", **self.asked)["words"]

    def write(self, word, url=None):
        """One more word. It is asked once: what fails after the word was taken would keep it twice."""
        return ask_code(url or self.shop.url(), "/write", 0, word=word, **self.asked)["words"]

    def keeps(self, words, when, url=None):
        if (there := self.words(url)) != words:
            raise RuntimeError(f"{when} it has {there}, and not {words}")

    def on_the_machine(self):
        """The ids of its containers and of its disks."""
        return {id for id, _ in self.shop.runs(self.id)}, {v["id"] for v in self.now()["volumes"]}

    def run(self, line):
        """What a line for a shell prints in its container."""
        return self.shop.run(line, self.now()["services"][0]["service_id"])

    def passwords(self):
        """Those in what it gives."""
        hidden = {v["name"] for v in self.now()["variables"] if v["text"] == DOTS}
        given = apps.confirmed(self.me, lambda: self.me.call("POST", f"{self.path}/variables/reveal"))["data"]
        found = {v["value"] if v["name"] in hidden else urllib.parse.urlsplit(v["value"]).password for v in given} - {None, ""}
        PASSWORDS.update(found)
        return found

    def says_no_password(self):
        passwords = self.passwords()
        if not passwords:
            raise RuntimeError("what it gives has no password in it")
        for service in self.now()["services"]:
            page = self.me.call("GET", f"/v1/environments/{self.shop.environment}/logs?service_id={service['service_id']}&limit=1000")
            if any(password in one["line"] for one in page["data"] for password in passwords):
                raise RuntimeError(f"the log of {service['service_name']} has its password in it")

    def remove(self):
        self.me.call("DELETE", self.path, {"confirm_name": self.first["name"]})


def calls_them(variables):
    return {v["name"]: v["key"] for v in variables}


def alone(shop, slug, left):
    """Added, used, updated, set to something else, taken away and brought back. What is left of it on the machine comes to `left`."""
    me, own, url = shop.me, shop.runs(), shop.url()
    check = me.call("POST", f"/v1/environments/{shop.environment}/addons/check", {"slug": slug})
    if check["errors"]:
        raise RuntimeError("the check refuses it: " + "; ".join(e["message"] for e in check["errors"]))
    addon = shop.add(slug)
    seen = {"runs_s": addon.starts()}
    if (given := calls_them(addon.first["variables"])) != calls_them(check["gives"]):
        raise RuntimeError(f"it gives {given}, and the check has said {calls_them(check['gives'])}")
    if shop.runs() != own:
        raise RuntimeError("the project's own code has started again because of it")
    shop.restart()
    word = secrets.token_hex(8)
    addon.keeps([], "at the beginning", url)
    if (there := addon.write(word, url)) != [word]:
        raise RuntimeError(f"it has {there} after one word was written")
    own = shop.runs()
    # The newest version once more: a new container on the same disk, while the project's code runs on.
    seen["again_s"] = apps.deployed(me, me.call("POST", f"{addon.path}/update", {})["deployment_id"])
    addon.keeps([word], "after an update", url)
    other = {q["name"]: next(c for c in q["choices"] if c != q["default"]) for q in addon.first["questions"] if q["type"] == "choice"}
    if other:
        addon.starts(me.call("PATCH", addon.path, {"values": other}))
        addon.keeps([word], CHANGED, url)
        answers = {q["name"]: q["default"] for q in addon.now()["questions"]}
        if wrong := {name: answers.get(name) for name, value in other.items() if answers.get(name) != value}:
            raise RuntimeError(f"{CHANGED} it says {wrong}, and not {other}")
    if slug in SAYS:
        line, number = SAYS[slug]
        if str(number) not in (said := addon.run(line)).split():
            raise RuntimeError(f"{CHANGED} its own program says {said.strip()[:200]}, and not {number}")
    names = {s["service_name"] for s in addon.now()["services"]}
    took = apps.watched(me, shop.project)
    seen["took_mib"], seen["in_its_settings_mib"] = sum(mib for name, mib in took.items() if name in names), addon.now()["memory_mb"]
    addon.says_no_password()
    containers, disks = addon.on_the_machine()
    addon.remove()
    drive.wait("its containers are gone", lambda: not apps.left_over(containers), apps.GONE_S, 2)
    if (now := addon.now())["variables"] or not now["purge_at"]:
        raise RuntimeError("it was taken away, and its variables are there still")
    seen["back_s"] = addon.starts(me.call("POST", f"{addon.path}/recover"))
    addon.keeps([word], "after it was brought back", url)
    more, same = addon.on_the_machine()
    left[slug] = [sorted(containers | more), sorted(disks | same)]
    if same != disks:
        raise RuntimeError("it came back with other disks")
    if shop.runs() != own:
        raise RuntimeError("the project's own code has started again meanwhile")
    addon.remove()
    if seen["runs_s"] > RUNS_S.get(slug, apps.READY_S):
        raise RuntimeError(f"it ran {seen['runs_s']} s after the click, not within {RUNS_S[slug]}: {json.dumps(seen)}")
    return seen


def none_is_kept_open():
    """No password of what was added stands in the server's logs, and in its database only sealed."""
    if not PASSWORDS:
        raise RuntimeError("there is no password to look for")
    open_ones, seen = PASSWORDS | {one.encode().hex() for one in PASSWORDS}, {}
    for where, line in {"logs": LOGGED, "database": KEPT}.items():
        lines = drive.on_machine("sh", "-c", line, timeout=180).splitlines()
        if wrong := [one for one in lines if any(password in one for password in open_ones)]:
            said = wrong[0]
            for password in open_ones:
                said = said.replace(password, "<password>")
            raise RuntimeError(f"{len(wrong)} lines of the server's {where} have one of their passwords: {said[:300]}")
        if not lines:
            raise RuntimeError(f"nothing was read of the server's {where}")
        seen[where] = len(lines)
    return {"passwords": len(PASSWORDS), "lines": seen}


def run(state_path, out_path):
    state = json.load(open(state_path))
    me, workspace, ok, left = apps.owner(state), state["workspace"], True, {}
    apps.catalogue_is_there(me)
    slugs = sorted((a["slug"] for a in me.call("GET", "/v1/apps")["data"] if a.get("gives")), key=lambda slug: (slug != "redis", slug))
    shop = Shop(me, me.call("POST", f"/v1/workspaces/{workspace}/projects", {"name": "Shop"}))

    def step(what, fn):
        nonlocal ok

        def or_say_why():
            try:
                return fn()
            except Exception:
                with contextlib.suppress(Exception):
                    for service, lines in apps.last_words(me, shop.project).items():
                        print("\n".join(f"     {service} | {one}" for one in lines), flush=True)
                raise

        done = apps.step(out_path, what, or_say_why)
        ok &= done
        return done

    def make_room():
        """For the next one, which needs the memory and the names."""
        for addon in me.call("GET", f"/v1/environments/{shop.environment}/addons")["data"]:
            if not addon["removed_at"]:
                me.call("DELETE", f"/v1/addons/{addon['id']}", {"confirm_name": addon["name"]})

    if not slugs:
        sys.exit("nothing in this catalogue can be added to a project")
    if not step("a project with code of its own", lambda: shop.deploy() and None):
        return True
    for slug in slugs:
        what = f"{slug} in a project: used, updated, set to something else, taken away and brought back"
        if not step(what, lambda slug=slug: alone(shop, slug, left)):
            with contextlib.suppress(Exception):
                make_room()
    if {"redis", "mysql"} <= set(slugs):
        life(shop, step, state, "mariadb" in slugs)
    step("none of their passwords is in the server's logs, or open in its database", none_is_kept_open)
    state["addons"] = {"project": shop.project, "left": left, **state.get("addons", {})}
    with open(state_path, "w") as f:
        json.dump(state, f)
    return not ok


def life(shop, step, state, mariadb):
    """Two of them beside the project's own code: what is done to the code leaves them alone."""
    me, words, added = shop.me, [secrets.token_hex(8)], {}

    def begin():
        # One under another name, and both with names besides that the project's code has for them.
        its = {"CACHE_HOST": "host", "CACHE_PASSWORD": "password"}
        added["cache"] = shop.add("redis", name="cache", variables={"REDIS_URL": "CACHE_URL"}, names=its)
        added["mysql"] = shop.add("mysql", names={"DATABASE_URL": "url"})
        for addon in added.values():
            addon.starts()
        shop.restart()
        shop.names_lead_there("after a restart")
        for addon in added.values():
            addon.write(words[0])
            addon.says_no_password()
        if mariadb:  # it gives what MySQL gives, and those names are taken
            check = me.call("POST", f"/v1/environments/{shop.environment}/addons/check", {"slug": "mariadb"})
            if wrong := {key for key in calls_them(check["gives"]).values() if not key.startswith("MARIADB_")}:
                raise RuntimeError(f"MariaDB beside MySQL would give {sorted(wrong)}")

    def undisturbed():
        them = {name: shop.runs(addon.id) for name, addon in added.items()}

        def still(when):
            for name, addon in added.items():
                if shop.runs(addon.id) != them[name]:
                    raise RuntimeError(f"{when} {name} has started again")
                addon.keeps(words, when)

        shop.deploy()
        still("after a deployment")
        shop.restart()
        still("after a restart")
        apps.deployed(me, me.call("POST", f"/v1/environments/{shop.environment}/rollback", {})["id"])
        still("after a rollback")

    def preview():
        made = shop.deploy(preview={"branch": "try"})
        there = Shop(me, shop.project, made["environment_id"])
        url, own_url = there.url(), shop.url()
        there.names_lead_there("in a preview")
        its = me.call("GET", f"/v1/environments/{there.environment}/addons")["data"]
        if {a["name"] for a in its} != set(added):
            raise RuntimeError(f"the preview has {[a['name'] for a in its]}")
        its = {a["name"]: Added(there, a) for a in its}
        ids = {id for addon in its.values() for of in addon.on_the_machine() for id in of} | {id for id, _ in there.runs()}
        for name, addon in its.items():
            addon.keeps([], "in a new preview", url)
            addon.write("of-the-preview", url)
            added[name].keeps(words, "beside a preview", own_url)
        # Nor does it come to those of production by their addresses.
        for host, port in (("cache", 6379), ("mysql", 3306)):
            found = ask_code(own_url, "/finds", host=host, port=port)
            if not found["answers"]:
                raise RuntimeError(f"the project's own code gets no connection to {host}")
            if ask_code(url, "/finds", host=found["address"], port=port)["answers"]:
                raise RuntimeError(f"a preview gets a connection to production's {host}")
        me.call("DELETE", f"/v1/environments/{there.environment}")
        began = time.monotonic()
        drive.wait("nothing of the preview is left", lambda: not apps.left_over(ids), 2 * apps.GONE_S, 3)
        return {"gone_s": round(time.monotonic() - began)}

    def backup():
        mysql = added["mysql"]
        id = me.call("POST", f"{mysql.path}/backups")["id"]

        def over():
            one = next(b for b in me.call("GET", f"{mysql.path}/backups")["data"] if b["id"] == id)
            return one if one["state"] in ("done", "failed") else None

        made = drive.wait("the backup", over, 600, 1)
        if made["state"] != "done":
            raise RuntimeError(f"the backup failed: {made['problem']} {made['problem_detail'] or ''}")
        mysql.write("after-the-backup")
        back = me.call("POST", f"{mysql.path}/restore", {"backup_id": id, "version": "now"})
        seconds = apps.deployed(me, back["deployment_id"])
        mysql.keeps(words, "after it went back to its backup")
        return {"stood_still_ms": made["stood_still_ms"], "back_s": seconds}

    if not step("Redis and MySQL beside a project's code", begin):
        return
    state["addons"] = {"asked": {name: addon.asked for name, addon in added.items()}, "words": words}
    step("a deployment, a restart and a rollback of the project leave them alone", undisturbed)
    step("a preview has its own, empty, and they are gone with it", preview)
    step("back to a backup of MySQL", backup)


def after(state_path, out_path):
    state = json.load(open(state_path))
    me, said = apps.owner(state), state["addons"]
    shop, left = Shop(me, said["project"]), said["left"]

    def all_back():
        url = shop.url()
        for asked in said.get("asked", {}).values():
            if (there := ask_code(url, "/read", 300, **asked)["words"]) != said["words"]:
                raise RuntimeError(f"{asked['what']} has {there}, and not {said['words']}")

    def day_is_over():
        """Those that were taken away: here their day is over at once."""
        apps.platform("UPDATE service_volumes SET delete_after = now() WHERE deleted_at IS NOT NULL")
        apps.platform("UPDATE addons SET purge_at = now() WHERE removed_at IS NOT NULL")
        ids = {id for containers, disks in left.values() for id in (*containers, *disks)}
        path = f"/v1/environments/{shop.environment}/addons"
        listed = lambda: [a["name"] for a in me.call("GET", path)["data"] if a["removed_at"]]  # noqa: E731
        drive.wait("nothing is left of those that were taken away", lambda: not listed() and not apps.left_over(ids), apps.GONE_S, 3)
        return {"of": len(left)}

    def with_its_project():
        added = me.call("GET", f"/v1/environments/{shop.environment}/addons")["data"]
        of = [Added(shop, addon).on_the_machine() for addon in added]
        containers = {id for ids, _ in of for id in ids} | {id for id, _ in shop.runs()}
        url, result = shop.url(), {"ok": True}
        apps.remove(me, shop.project)
        more = apps.nothing_is_left([(result, containers, {id for _, ids in of for id in ids}, [url])])
        rows = apps.platform("SELECT (SELECT count(*) FROM addons) + (SELECT count(*) FROM projects WHERE addon_of IS NOT NULL)")
        if more or not result["ok"] or rows != "0":
            raise RuntimeError(f"{more or ''} {result.get('error', '')} {rows} rows of them in the console".strip())
        return {"of": len(added)}

    ok = apps.step(out_path, "after a restart of the server the project's code finds them, with their content", all_back)
    ok &= apps.step(out_path, "nothing is left of those that were taken away, once their day is over", day_is_over)
    ok &= apps.step(out_path, "a project that is deleted takes them with it", with_its_project)
    return not ok


if __name__ == "__main__":
    apps.names_lead_to_the_edge()
    sys.exit(1 if {"run": run, "after": after}[sys.argv[1]](*sys.argv[2:]) else 0)
