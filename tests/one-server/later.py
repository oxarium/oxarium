#!/usr/bin/env python3
"""A bucket for a server that was installed without one (real.sh, the install with only Enter).

  later.py STATE.json RESULTS.jsonl OXA
        what works before; then `oxa settings storage` (OXA, the command-line tool) typed in a terminal
        as on the operator's laptop; then, with nothing else done, what the server does by itself.
        One line per check in RESULTS.jsonl; exits 0 when it got to its end, whatever they say.

The bucket is the one that tests/recover/bucket.sh started on the runner: bucket.env and bucket.secret
in the working directory. env: as drive.py (CONSOLE, ADMIN_EMAIL, ADMIN_PASSWORD_FILE, CA, SSH_KEY).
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

WAITING_CHUNKS = "/var/lib/oxarium-node/logs/chunks"


class Check:
    def __init__(self, path):
        self.path = path

    def note(self, test, ok, said="", seconds=None):
        line = {"test": test, "ok": bool(ok), "said": str(said)[:400]}
        if seconds is not None:
            line["seconds"] = round(seconds)
        with open(self.path, "a") as f:
            f.write(json.dumps(line) + "\n")
        took = "" if seconds is None else f": {round(seconds)} s"
        print(("ok   " if ok else "FAIL ") + test + took + ("" if ok else f" ({line['said']})"), flush=True)
        return bool(ok)

    def until(self, test, since, limit, probe):
        """Asks `probe` until it says yes: (True, what it says) or (False, why not yet)."""
        ok, said = False, "never asked"
        while time.time() - since < limit:
            try:
                ok, said = probe()
            except Exception as error:  # noqa: BLE001 - the server restarts in between
                ok, said = False, error
            if ok:
                break
            time.sleep(3)
        self.note(test, ok, said, time.time() - since if ok else None)
        return said if ok else None


def moment(text):
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def machine_now():
    """The machine's clock: what the server writes down is compared with this, not with the runner's."""
    return int(drive.on_machine("date", "+%s"))


def features(owner):
    return set(owner.call("GET", "/v1/meta")["features"])


def before(check, owner, databases):
    have = features(owner)
    check.note("without a bucket: databases, sign-in and billing are on, logs are not",
               {"databases", "auth", "billing"} <= have and "logs" not in have, sorted(have))
    for kind, path in databases.items():
        mode = owner.call("GET", path)["backup"]["mode"]
        listed = owner.call("GET", f"{path}/backups")
        refused = owner.call("POST", f"{path}/backups", {}, expect=(501,))
        check.note(f"without a bucket: the {kind}'s database runs, says that backups are off and takes none",
                   mode == "off" and listed["data"] == [] and refused["code"] == "not_supported",
                   f"{mode} {listed['data']} {refused.get('code')}")
    platform = owner.call("GET", "/v1/instance/backups")["state"]
    check.note("without a bucket: the platform says that it has no backup of its own", platform == "off", platform)
    waiting = drive.on_machine("sh", "-c", f"ls {WAITING_CHUNKS} | wc -l")
    check.note("without a bucket: no output of the apps piles up on the server",
               waiting.isdigit() and int(waiting) < 10, f"{waiting} files wait")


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


def restore(check, owner, path):
    """A row written now is in a full backup made now, and in a database restored from it."""
    word = f"kept {secrets.token_hex(6)}"
    owner.call("POST", f"{path}/query", {"sql": f"INSERT INTO notes (body) VALUES ('{word}')", "read_only": False})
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
    if not name:
        return
    start = time.time()
    made = owner.call("POST", f"{path}/restore", {"target": {"backup": name}})

    def answers():
        now = owner.call("GET", f"/v1/databases/{made['id']}")
        if now["status"] != "ready":
            return False, f"{now['status']} {now.get('status_message')}"
        rows = owner.call("POST", f"/v1/databases/{made['id']}/query",
                          {"sql": f"SELECT count(*) FROM notes WHERE body = '{word}'"})["rows"]
        return str(rows[0][0]) == "1", f"rows {rows}"

    check.until("restored from the bucket into a preview, with the row written before the backup", start, 420, answers)
    owner.call("DELETE", f"/v1/environments/{made['environment_id']}")


def main():
    state_path, results, oxa = sys.argv[1:4]
    state = json.load(open(state_path))
    check = Check(results)
    owner = drive.sign_in(os.environ["ADMIN_EMAIL"], open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip(),
                          state["totp_secret"])
    shared = owner.call("GET", f"/v1/workspaces/{state['workspace']}/database")["id"]
    databases = {"project": f"/v1/databases/{state['database']}", "workspace": f"/v1/databases/{shared}"}
    before(check, owner, databases)
    changed = machine_now()
    if not set_bucket(check, os.path.abspath(oxa), state["totp_secret"]):
        return
    since = time.time()

    def logs_on():
        have = features(owner)
        return "logs" in have, sorted(have)

    check.until("the server took the bucket (after its restart the console has logs)", since, 120, logs_on)
    # Output from now on. The agent hands it over after a minute at most.
    word = f"said-{secrets.token_hex(6)}"
    drive.visit(state, owner.opener, f"/say?word={word}")
    spoken = time.time()

    def shown():
        lines = owner.call("GET", f"/v1/environments/{state['environment']}/logs?q={word}")["data"]
        return any(word in line["line"] for line in lines), f"{len(lines)} lines"

    for kind, path in databases.items():
        def backed_up(path=path):
            backups = [b for b in owner.call("GET", f"{path}/backups")["data"] if moment(b["finished_at"]) >= changed]
            now = owner.call("GET", path)["backup"]
            return bool(backups) and now["mode"] != "off" and now["healthy"], json.dumps(now)

        check.until(f"the {kind}'s database, there since before, has its first backup and is healthy",
                    since, 420, backed_up)
    check.until("what the app prints is in the console's logs", spoken, 240, shown)
    restore(check, owner, databases["project"])

    def platform():
        now = owner.call("GET", "/v1/instance/backups")
        return now["state"] == "ok" and now["recovery_key"]["id"], f"{now['state']}, key {now['recovery_key']['id']}"

    check.until("the platform has backed itself up, and the console knows the recovery key's id", since, 900, platform)


if __name__ == "__main__":
    main()
