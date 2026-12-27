#!/usr/bin/env python3
"""A server that its owner makes larger, and smaller again, as providers do it: shut down, and started with other hardware. The
part `size` of apps.sh (README.md beside this file).

    server_size.py small STATE.json OUT.jsonl     as it was installed, with 1 GB: an app with a database runs. An app that is
                                                  too large for the server is refused, and so is a repository
    server_size.py larger STATE.json OUT.jsonl    with 4 GB, and more processors and disk: that app runs, and a project is built
                                                  with its part of so much
    server_size.py again STATE.json OUT.jsonl     with 1 GB once more: all of it runs on, and its next versions too. What is
                                                  new is refused as before

env: as apps.py.
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "one-server")]
import apps  # noqa: E402 - the client of the store
import drive  # noqa: E402 - the gate's own client
import from_git  # noqa: E402 - projects from their repositories

BACK_S = 300  # from the machine's start until the console lets somebody in
TOLD_S = 60  # from then until it knows what the server has now
HAS = """awk '/^MemTotal:/ {print int($2 / 1024)}' /proc/meminfo; nproc
  df -k --output=used,avail / | awk 'NR == 2 {print int(($1 + $2) / 1048576)}'"""


def large(version):
    """An app that says of its three containers that they need 512 MiB each. They count more than all that a server with 1 GB has
    for apps."""
    part = "  {}:\n    image: traefik/whoami:" + version + "\n    mem_reservation: 512m\n"
    return "services:\n" + part.format("web") + '    ports: ["8080:80"]\n' + part.format("search") + part.format("jobs")


def signed_in(state):
    began = time.monotonic()
    while True:
        try:
            return apps.owner(state)
        except (OSError, RuntimeError):
            if time.monotonic() - began > BACK_S:
                raise
            time.sleep(3)


def begin(state_path):
    state = json.load(open(state_path))
    return state, signed_in(state), state["workspace"]


def keep(state_path, state):
    with open(state_path, "w") as f:
        json.dump(state, f)


def is_known(me):
    """What the machine has now, once the console says the same."""
    memory, cpus, disk = (int(number) for number in drive.on_machine("sh", "-c", HAS).split())
    has = {"memory_mib": memory, "cpus": cpus, "disk_gib": disk}

    def there():
        said = me.call("GET", "/v1/admin/nodes")["data"][0]["capacity"]
        return {
            "memory_mib": said["memory_bytes"] >> 20,
            "cpus": said["cpu_millis"] // 1000,
            "disk_gib": said["disk_bytes"] >> 30,
        } == has

    drive.wait(f"the console's {has}", there, TOLD_S, 1)
    return has


def its_database_has_half(memory):
    """The Postgres that the apps share may have up to half of the server. That follows its size, without a new start."""
    postgres = apps.platform("SELECT id FROM instances WHERE kind = 'postgres'")

    def there():
        most = drive.on_machine("sh", "-c", f"cat /sys/fs/cgroup/oxarium/i-{postgres}-*/memory.max")
        return most.isdigit() and abs(int(most) / (1 << 20) - memory / 2) <= 64 and int(most) >> 20

    return {"database_mib": drive.wait("the database's half of the memory", there, TOLD_S, 2)}


def offers(me):
    """Whether it builds, and why not."""
    meta = me.call("GET", "/v1/meta")
    return "git" in meta["features"], meta.get("cannot_build")


def is_refused(me, workspace):
    """The large app, before anything of it is made."""
    body = {"compose": large("v1.11")}
    errors = me.call("POST", f"/v1/workspaces/{workspace}/apps/check", body)["errors"]
    if [error["code"] for error in errors] != ["too_much_memory"]:
        raise RuntimeError(f"the check says {errors}")
    try:
        me.call("POST", f"/v1/workspaces/{workspace}/apps", {**body, "name": "Too large"})
    except drive.Refused as refused:
        if refused.status == 422:
            return {"why": errors[0]["message"]}
        raise
    raise RuntimeError("it takes an app that it has no room for")


def containers(me, projects):
    """The ids of what runs of each project."""
    def of(project):
        services = me.call("GET", f"/v1/environments/{apps.environment_of(me, project)}/services")["data"]
        return sorted(i["id"] for service in services for i in service["instances"])

    return {name: of(project) for name, project in projects.items()}


def small(state_path, out_path):
    state, me, workspace = begin(state_path)
    projects = state["projects"] = {}
    apps.catalogue_is_there(me)

    def with_a_database():
        has, app, made = is_known(me), me.call("GET", "/v1/apps/miniflux"), []
        state["has"] = has
        seen = apps.install(me, workspace, {"slug": "miniflux", "values": apps.questions(app)}, app["name"], made)
        projects["miniflux"] = made[0]
        return {**has, "open_s": seen["open_s"], **its_database_has_half(has["memory_mib"])}

    ok = apps.step(out_path, "with 1 GB: an app with a database", with_a_database)
    ok &= apps.step(out_path, "with 1 GB: an app that is too large for the server is refused", lambda: is_refused(me, workspace))
    ok &= apps.step(out_path, "with 1 GB: it says that it builds nothing", lambda: from_git.too_small(me, workspace))
    keep(state_path, state)
    return not ok


def larger(state_path, out_path):
    state, me, workspace = begin(state_path)
    projects = state["projects"]

    def it_is_seen():
        has = is_known(me)
        if same := [what for what, much in state["has"].items() if has[what] <= much]:
            raise RuntimeError(f"the machine has no more {', '.join(same)} than before: {has}")
        if (now := offers(me)) != (True, None):
            raise RuntimeError(f"it builds nothing: {now[1]}")
        apps.open_pages(me, projects["miniflux"])
        return {**has, **its_database_has_half(has["memory_mib"])}

    def takes_the_large_one():
        made = []
        seen = apps.install(me, workspace, {"compose": large("v1.11")}, "Large", made)
        projects["large"] = made[0]
        return {"open_s": seen["open_s"]}

    def builds_with_more():
        made, memory = [], is_known(me)["memory_mib"]
        project = from_git.new_project(me, workspace, "Public", made)
        project.link(url=from_git.PUBLIC, production_branch=from_git.BRANCH)
        deployment = me.call("POST", f"/v1/environments/{project.environment}/deployments", {"source": {"type": "git"}})
        its = "SELECT memory_bytes >> 20 FROM instances WHERE kind = 'build'"
        part = int(drive.wait("the build", lambda: apps.platform(its), 120, 1))
        ready = apps.deployed(me, deployment["id"])
        if from_git.TITLE not in (page := apps.answers(project.url())):
            raise RuntimeError(f"its page is {page}")
        projects["public"] = made[0]
        if abs(part - memory * 2 / 5) > 16:
            raise RuntimeError(f"its build had {part} MiB of {memory}, and not two fifths")
        return {"ready_s": ready, "build_mib": part}

    ok = apps.step(out_path, "started again with 4 GB: the console knows, and what ran there runs", it_is_seen)
    ok &= apps.step(out_path, "with 4 GB: the app that was refused is there", takes_the_large_one)
    ok &= apps.step(out_path, "with 4 GB: a project is built with its part of the larger server", builds_with_more)
    state["containers"] = containers(me, projects)
    keep(state_path, state)
    return not ok


def again(state_path, out_path):
    state, me, workspace = begin(state_path)
    projects, before = state["projects"], state["containers"]

    def pages():
        for name, project in projects.items():
            if name == "public":
                apps.answers(from_git.Project(me, project).url())
            else:
                apps.open_pages(me, project)

    def runs_on():
        has = is_known(me)
        pages()
        if (now := containers(me, projects)) != before:
            raise RuntimeError(f"it has other containers: {before} before, {now} now")
        return {**has, "projects": len(projects), **its_database_has_half(has["memory_mib"])}

    def next_versions():
        seen = {"miniflux_s": apps.update(me, projects["miniflux"])}
        if "large" in projects:
            seen["large_s"] = apps.update(me, projects["large"], {"compose": large("v1.10")})
        if "public" in projects:
            from_git.Project(me, projects["public"]).restart()
        pages()
        now = containers(me, projects)
        if same := [name for name in projects if set(now[name]) & set(before[name])]:
            raise RuntimeError(f"{', '.join(same)}: some of the containers from before are there still")
        return seen

    def nothing_new():
        seen = is_refused(me, workspace)
        if (now := offers(me)) != (False, "too_small"):
            raise RuntimeError(f"it builds: {now}")
        if "public" in projects:
            path = f"/v1/environments/{apps.environment_of(me, projects['public'])}/deployments"
            try:
                me.call("POST", path, {"source": {"type": "git"}})
            except drive.Refused as refused:
                if refused.status != 409 or "takes 2 GB of memory" not in f"{refused}":
                    raise
            else:
                raise RuntimeError("it begins a build")
        # Said here, and no failure: these apps came to a larger server, and what they need may be more than this one has.
        return {**seen, "ended_by_the_kernel": apps.ended_for_memory(0)}

    ok = apps.step(out_path, "started again with 1 GB: everything on it runs on, in the same containers", runs_on)
    ok &= apps.step(out_path, "with 1 GB again: the next versions of all of it run", next_versions)
    ok &= apps.step(out_path, "with 1 GB again: what is new is refused, and nothing is built", nothing_new)
    return not ok


if __name__ == "__main__":
    apps.names_lead_to_the_edge()
    sys.exit(1 if {"small": small, "larger": larger, "again": again}[sys.argv[1]](*sys.argv[2:]) else 0)
