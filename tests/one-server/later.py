#!/usr/bin/env python3
"""A server that keeps its backups itself, and the bucket that takes over from it later.

  later.py STATE.json RESULTS.jsonl OXA
        after an install with only Enter (real.sh): what `here` below looks at; a backup as a file and the
        workspace's export, whose links have to open from outside the server; then `oxa settings storage`
        (OXA, the command-line tool) typed in a terminal as on the operator's laptop; then, with nothing
        else done, what the server does by itself; at the end the disk is almost full for a minute or two.
        Exits 0 when it got to its end, whatever the checks say.
  later.py here STATE.json RESULTS.jsonl SINCE WHEN
        on the server's own storage: both databases have a backup that ended after SINCE (epoch seconds of
        the machine) without being asked, and go back 3 days; what the app prints is in the logs; the
        project's database comes back in a preview as it was at a moment; the platform has its backup too.
        WHEN is said behind each check. Exits 0 when all of them passed.

One line per check in RESULTS.jsonl. The bucket is the one that tests/recover/bucket.sh started on the
runner: bucket.env and bucket.secret in the working directory. env: as drive.py (CONSOLE, ADMIN_EMAIL,
ADMIN_PASSWORD_FILE, CA, SSH_KEY).
"""

import datetime
import json
import os
import secrets
import sys
import time

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import drive  # noqa: E402 - the gate's own client, beside this file
import real  # noqa: E402 - the terminal it types in
from check import Check, in_the_logs, say  # noqa: E402

STORAGE = "/v1/instance/settings/storage"
# Leaves 600 MiB: below 1 GiB (5 % of a disk of more than 20 GiB) the databases take no writes.
FILL = """set -e
cd /var/lib/oxarium-node
fallocate -l $(($(df -B1 --output=avail . | tail -n 1) - 600 * 1024 * 1024)) one-server-fill
df -h . | tail -n 1
"""
# The containers of a database as the agent names them. Its list has secrets in it: only names leave the machine.
CONTAINERS = """import json, sys
with open("/var/lib/oxarium-node/desired.json") as f:
    for i in json.load(f)["instances"]:
        if i["spec"].get("database_id") == sys.argv[1]:
            print(f"i-{i['id']}-g{i['generation']}")
"""
ARCHIVES = "/var/lib/oxarium/storage/objects"
WORDS = "CREATE TABLE IF NOT EXISTS words (word text NOT NULL)"


def moment(text):
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def machine_now():
    """The machine's clock: what the server writes down is compared with this, not with the runner's."""
    return int(drive.on_machine("date", "+%s"))


def features(owner):
    return set(owner.call("GET", "/v1/meta")["features"])


def the_owner(state):
    owner = drive.sign_in(os.environ["ADMIN_EMAIL"], open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip(),
                          state["totp_secret"])
    owner.totp_secret = state["totp_secret"]
    return owner


def confirm(owner):
    """Whoever deletes a database has signed in, or said so again, within the last ten minutes."""
    time.sleep(30 - time.time() % 30 + 1)   # a code of a step that no sign-in used yet
    owner.call("POST", "/v1/auth/confirm", {"code": drive.totp(owner.totp_secret)})


def its_databases(owner, state):
    shared = owner.call("GET", f"/v1/workspaces/{state['workspace']}/database")["id"]
    return {"project": f"/v1/databases/{state['database']}", "workspace": f"/v1/databases/{shared}"}


def healthy(owner, path, since, days):
    """A backup of it ended after `since`, nothing is wrong, and it goes back that many days."""
    newer = [b for b in owner.call("GET", f"{path}/backups")["data"] if moment(b["finished_at"]) >= since]
    now = owner.call("GET", path)["backup"]
    return bool(newer) and now["mode"] != "off" and now["healthy"] and now["pitr_days"] == days, json.dumps(now)


def on_this_server(check, owner, state, databases, since, when):
    """What a server without a bucket has, with nothing done for it."""
    begin = time.time()
    have = features(owner)
    check.note(f"databases, sign-in, billing and logs are on{when}",
               {"databases", "auth", "billing", "logs"} <= have, sorted(have))
    place = owner.call("GET", STORAGE)
    said = (place["source"], place["values"].get("pitr_days"))
    check.note(f"the settings say that the backups are on this server and go back 3 days{when}", said == ("server", 3), said)
    for kind, path in databases.items():
        check.until(f"the {kind}'s database has a backup without being asked, is healthy and goes back 3 days{when}",
                    begin, 420, lambda path=path: healthy(owner, path, since, 3))
    word, spoken = say(state, owner.opener), time.time()
    in_the_logs(check, owner, state, word, spoken, when)
    restore_to_a_time(check, owner, databases["project"], when)
    drive.on_machine("oxarium-install", "backup", "--now", timeout=300)
    platform = owner.call("GET", "/v1/instance/backups")
    newest = platform["last_good"] or {}
    check.note(f"the platform backs itself up there too{when}",
               platform["state"] == "ok" and (newest["object"] or "").startswith("platform/"),
               f"{platform['state']}, {newest.get('object')}")


def opened(url):
    """The file behind a link, as somebody's browser gets it: from outside the server, without a session."""
    with drive.Client().opener.open(url, timeout=300) as answer:
        return answer.read()


def files_for_people(check, owner, state, path):
    """A backup as a file, and all of the workspace's data to take away. Gives the links that it got (they
    open the files, so they are in no result)."""
    begin, links = time.time(), []
    newest = owner.call("GET", f"{path}/backups")["data"][0]["name"]
    asked = owner.call("POST", f"{path}/backups/{newest}/download", {})["id"]

    def dumped():
        now = owner.call("GET", f"{path}/downloads/{asked}")
        if now["status"] != "ready":
            return False, f"{now['status']} {now['error']}"
        file = opened(now["url"])
        links.append(now["url"])
        return file.startswith(b"PGDMP") and len(file) == now["size_bytes"], f"{len(file)} of {now['size_bytes']} bytes"

    check.until("a backup as a file: its link opens from outside the server", begin, 420, dumped)
    begin, exports = time.time(), f"/v1/workspaces/{state['workspace']}/exports"
    owner.call("POST", exports)

    def exported():
        now = owner.call("GET", exports)["data"][0]
        if now["status"] != "ready":
            return False, f"{now['status']} {now['error']}"
        dumps = {file["name"]: opened(file["url"]) if file["url"] else file["error"].encode() for file in now["files"]}
        about = json.loads(dumps.pop("workspace.json"))
        whole = len(dumps) >= 2 and all(dump.startswith(b"PGDMP") for dump in dumps.values())
        return whole and about["format"].startswith("oxarium.workspace-export."), {n: len(d) for n, d in dumps.items()}

    check.until("the workspace's export: each of its files opens from outside the server", begin, 900, exported)
    return links


def set_bucket(check, oxa, secret):
    bucket = dict(line.strip().split("=", 1) for line in open("bucket.env") if "=" in line)
    command = [
        oxa, "settings", "--email", os.environ["ADMIN_EMAIL"], "storage",
        "--endpoint", bucket["OXARIUM_S3_ENDPOINT"], "--region", bucket["OXARIUM_S3_REGION"],
        "--bucket", bucket["OXARIUM_S3_BUCKET"], "--path-style",
        "--access-key-id", bucket["OXARIUM_S3_ACCESS_KEY_ID"], "--secret-file", "bucket.secret",
    ]
    env = dict(os.environ, OXA_API_URL=drive.CONSOLE, OXA_CA_FILE=os.environ["CA"], HOME=os.path.abspath("laptop-home"))
    os.makedirs(env["HOME"], mode=0o700, exist_ok=True)
    password = open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip()
    t = real.terminal.Term(command, env)
    shown, code = "", 1
    try:
        shown += t.expect(r"Password \(hidden\): ", 60)
        t.send(password)
        shown += t.expect(r"authenticator app.*?: ", 60)
        time.sleep(30 - time.time() % 30 + 1)   # a code of a step that no sign-in used yet
        t.send(drive.totp(secret))
        rest, code = real.drain(t, 120)
        shown += rest
    except SystemExit as stuck:
        shown += str(stuck)
    leaked = password in shown or open("bucket.secret").read().strip() in shown
    said = " ".join(shown.split())
    check.note("`oxa settings storage` from a laptop: checked, stored, and no secret shown",
               code == 0 and not leaked and "Checked and stored" in said,
               "a secret showed" if leaked else f"exit {code}: {said[-300:]}")
    return code == 0


def run(owner, path, sql):
    return owner.call("POST", f"{path}/query", {"sql": sql, "read_only": False})["rows"]


def come_back(check, owner, path, target, test, sql, want, archived_here=False):
    """Restores the database into a preview, looks at it there with `sql`, and deletes both again: it stops at once,
    and the row it got last is in its archive (looked up where that is on this server, `archived_here`)."""
    start = time.time()
    made = owner.call("POST", f"{path}/restore", {"target": target})

    def answers():
        now = owner.call("GET", f"/v1/databases/{made['id']}")
        if now["status"] != "ready":
            return False, f"{now['status']} {now.get('status_message')}"
        rows = owner.call("POST", f"/v1/databases/{made['id']}/query", {"sql": sql})["rows"]
        return [str(cell) for cell in rows[0]] == want, f"rows {rows}"

    check.until(test, start, 420, answers)
    try:   # An environment with a database in it is not deleted: the database first, by its name.
        confirm(owner)
        container = drive.on_machine("python3", "-c", CONTAINERS, made["id"])
        restored = f"/v1/databases/{made['id']}"
        run(owner, restored, WORDS)
        # 14 MB at random: with less, the last segment is through before anything could stand in its way.
        segment = run(owner, restored, "INSERT INTO words SELECT string_agg(gen_random_uuid()::text, '') "
                                       "FROM generate_series(1, 400000) "
                                       "RETURNING pg_walfile_name(pg_current_wal_insert_lsn())")[0][0]
        owner.call("DELETE", f"/v1/databases/{made['id']}", {"confirm_name": made["ref"]})
        deleted = time.time()
        owner.call("DELETE", f"/v1/environments/{made['environment_id']}")
        check.note(f"the restored database and its preview are deleted again ({test})", True)
    except RuntimeError as error:
        check.note(f"the restored database and its preview are deleted again ({test})", False, error)
        return

    def gone():
        there = drive.on_machine("ctr", "-n", "oxarium", "containers", "ls", "-q").split()
        if not container or not there or container in there:
            return False, f"{container or 'no container known'}, of {len(there)} there"
        if not archived_here:
            return True, "gone"
        kept = drive.on_machine("find", ARCHIVES, "-path", f"*/{made['id']}~/*", "-name", f"{segment}*")
        return bool(kept), kept or f"gone, but {segment} is not in its archive"

    last = ", the row it got last in its archive" if archived_here else ""
    check.until(f"its container is gone within 20 s{last} ({test})", deleted, 20, gone)


def restore_to_a_time(check, owner, path, when):
    """Of two words written a few seconds apart, the database as it was between them has the first."""
    first, second = (f"{word} {secrets.token_hex(6)}" for word in ("kept", "undone"))
    run(owner, path, WORDS)
    run(owner, path, f"INSERT INTO words VALUES ('{first}')")
    time.sleep(3)
    between = run(owner, path, "SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"')")[0][0]
    time.sleep(3)
    run(owner, path, f"INSERT INTO words VALUES ('{second}')")
    asked = time.time()

    def reached():
        latest = owner.call("GET", path)["backup"]["latest_restore_at"]
        return latest is not None and moment(latest) >= moment(between), f"back to {latest}, wanted {between}"

    # The changes leave the database every five minutes.
    if not check.until(f"a moment of a few minutes ago can be chosen for a restore{when}", asked, 420, reached):
        return
    come_back(check, owner, path, {"time": between},
              f"restored to that moment into a preview: what came before it is there, what came after is not{when}",
              f"SELECT count(*) FILTER (WHERE word = '{first}'), count(*) FILTER (WHERE word = '{second}') FROM words",
              ["1", "0"], archived_here=True)


def restore(check, owner, path):
    """A row written now is in a full backup made now, and in a database restored from it."""
    word = f"kept {secrets.token_hex(6)}"
    run(owner, path, f"INSERT INTO notes (body) VALUES ('{word}')")
    asked, written = time.time(), machine_now()

    def taken():
        owner.call("POST", f"{path}/backups", {}, expect=(204,))
        return True, "asked"

    if not check.until("a full backup when the owner asks for one", asked, 300, taken):
        return

    def listed():
        newer = [b for b in owner.call("GET", f"{path}/backups")["data"] if moment(b["started_at"]) >= written]
        return bool(newer), newer[0]["name"] if newer else "none yet"

    name = check.until("and it is in the list", asked, 300, listed)
    if name:
        come_back(check, owner, path, {"backup": name},
                  "restored from the bucket into a preview, with the row written before the backup",
                  f"SELECT count(*) FROM notes WHERE body = '{word}'", ["1"])


def without_room(check, owner, state):
    """With the disk almost full the site cannot write, and with room again it can. It is asked all the time,
    as a busy app is: its session with the database is never given up in between."""
    def page():
        try:
            drive.visit(state, owner.opener, "/")   # counts the visit
        except RuntimeError as error:
            return str(error)
        return "it writes"

    def refused():
        said = page()
        return "read-only" in said, said

    def written():
        said = page()
        return said == "it writes", said

    begin = time.time()
    print(drive.on_machine("sh", "-c", FILL), flush=True)
    full = check.until("with the disk almost full the site's database takes no writes", begin, 180, refused)
    drive.on_machine("rm", "-f", "/var/lib/oxarium-node/one-server-fill")
    if full:
        check.until("with room again the site writes, though it was never idle", time.time(), 90, written)


def here_alone(state_path, results, since, when):
    state = json.load(open(state_path))
    state.setdefault("app", f"https://web-{state['ref']}.apps.{drive.DOMAIN}")
    check = Check(results)
    owner = the_owner(state)
    on_this_server(check, owner, state, its_databases(owner, state), float(since), f", {when}")
    sys.exit(1 if check.failed else 0)


def main():
    if len(sys.argv) == 6 and sys.argv[1] == "here":
        here_alone(*sys.argv[2:])
    state_path, results, oxa = sys.argv[1:4]
    state = json.load(open(state_path))
    check = Check(results)
    owner = the_owner(state)
    databases = its_databases(owner, state)
    on_this_server(check, owner, state, databases, 0, ", without a bucket")
    links = files_for_people(check, owner, state, databases["project"])
    changed = machine_now()
    if not set_bucket(check, os.path.abspath(oxa), state["totp_secret"]):
        return
    since = time.time()

    def taken():
        now = owner.call("GET", STORAGE)
        return now["source"] == "api" and now["applied"], f"{now['source']}, applied: {now['applied']}"

    check.until("the server took the bucket (after its restart)", since, 120, taken)
    # Output from now on. The agent hands it over after a minute at most.
    word, spoken = say(state, owner.opener), time.time()

    for kind, path in databases.items():
        check.until(f"the {kind}'s database has its first backup in the bucket, is healthy and goes back 7 days now",
                    since, 420, lambda path=path: healthy(owner, path, changed, 7))
    in_the_logs(check, owner, state, word, spoken, ", soon after the bucket came")
    if links:
        check.until("a link to a file from before the bucket came still opens", since, 60,
                    lambda: (opened(links[-1]).startswith(b"PGDMP"), "opened"))
    restore(check, owner, databases["project"])

    def platform():
        now = owner.call("GET", "/v1/instance/backups")
        return now["state"] == "ok" and now["recovery_key"]["id"], f"{now['state']}, key {now['recovery_key']['id']}"

    check.until("the platform has backed itself up, and the console knows the recovery key's id", since, 900, platform)
    without_room(check, owner, state)


if __name__ == "__main__":
    main()
