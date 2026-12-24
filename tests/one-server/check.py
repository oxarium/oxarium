#!/usr/bin/env python3
"""Checks of a running server, one line each in RESULTS.jsonl (later.py has more of them).

  check.py logs STATE.json RESULTS.jsonl WHEN
        what the site prints is found in the console's logs, a minute or two after it was printed
  check.py secrets FILE RESULTS.jsonl
        no password, key or token is in FILE, what the services logged; one that is there gets replaced
        by its name, because FILE goes into the run's artifact

Exits 0 when the check passed. env for `logs`: as drive.py (CONSOLE, ADMIN_EMAIL, ADMIN_PASSWORD_FILE, CA,
SSH_KEY). `secrets` knows this run's own from the working directory, others by what they look like.
"""

import json
import os
import re
import secrets
import sys
import time

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import drive  # noqa: E402 - the gate's own client, beside this file

SECRET_FILES = ("admin-password", "bucket.secret")
SECRET_FIELDS = ("token", "totp_secret", "end_user_password", "kept_refresh_token", "console_cookie")
SECRET_LOOKS = {
    "a token or key of ours": r"\box[jst]_[A-Za-z0-9_-]{16,}",
    "a recovery key": r"\bOXR1-[A-Z0-9-]{20,}",
    "an access token": r"\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}",
    "an address with a password": r"://[^/\s:@\"]+:[^@/\s\"]{8,}@",
    "a password in a statement": r"(?i)\bpassword\s+'[^'\s]{4,}'",
}


class Check:
    def __init__(self, path):
        self.path = path
        self.failed = False

    def note(self, test, ok, said="", seconds=None):
        line = {"test": test, "ok": bool(ok), "said": str(said)[:400]}
        if seconds is not None:
            line["seconds"] = round(seconds)
        with open(self.path, "a") as f:
            f.write(json.dumps(line) + "\n")
        self.failed = self.failed or not ok
        took = "" if seconds is None else f": {round(seconds)} s"
        print(("ok   " if ok else "FAIL ") + test + took + ("" if ok else f" ({line['said']})"), flush=True)
        return bool(ok)

    def until(self, test, since, limit, probe):
        """Asks `probe` (once at least) until it says yes; returns what it says then, or None when the time is up."""
        while True:
            try:
                ok, said = probe()
            except Exception as error:  # noqa: BLE001 - the server restarts in between
                ok, said = False, error
            if ok or time.time() - since >= limit:
                break
            time.sleep(3)
        self.note(test, ok, said, time.time() - since if ok else None)
        return said if ok else None


def say(state, opener):
    """The site prints a word that nobody printed before."""
    word = f"said-{secrets.token_hex(6)}"
    drive.visit(state, opener, f"/say?word={word}")
    return word


def in_the_logs(check, owner, state, word, since, when=""):
    def shown():
        lines = owner.call("GET", f"/v1/environments/{state['environment']}/logs?q={word}")["data"]
        return any(word in line["line"] for line in lines), f"{len(lines)} lines"

    check.until("what the app prints is in the console's logs" + when, since, 240, shown)


def logs(check, state_path, when):
    test = ", " + when
    try:
        state = json.load(open(state_path))
        owner = drive.sign_in(os.environ["ADMIN_EMAIL"], open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip(),
                              state["totp_secret"])
        word, since = say(state, owner.opener), time.time()
    except Exception as error:  # noqa: BLE001 - it is a result too
        check.note("what the app prints is in the console's logs" + test, False, error)
        return
    in_the_logs(check, owner, state, word, since, test)


def known_secrets():
    known = {name: open(name).read().strip() for name in SECRET_FILES if os.path.exists(name)}
    if os.path.exists("state.json"):
        state = json.load(open("state.json"))
        known.update({name: state[name] for name in SECRET_FIELDS if state.get(name)})
    return {name: value for name, value in known.items() if len(value) >= 8}


def no_secrets(check, path):
    text = open(path, errors="replace").read()
    found = []
    for name, value in known_secrets().items():
        if value in text:
            found.append(name)
            text = text.replace(value, f"<{name}>")
    for name, look in SECRET_LOOKS.items():
        text, times = re.subn(look, f"<{name}>", text)
        if times:
            found.append(f"{name}, {times} times")
    if found:
        with open(path, "w") as f:
            f.write(text)
    lines = text.count("\n")
    check.note("no password, key or token is in what the services logged", lines > 0 and not found,
               f"found: {'; '.join(found)}" if found else f"{lines} lines")


def main():
    if len(sys.argv) == 5 and sys.argv[1] == "logs":
        check = Check(sys.argv[3])
        logs(check, sys.argv[2], sys.argv[4])
    elif len(sys.argv) == 4 and sys.argv[1] == "secrets":
        check = Check(sys.argv[3])
        no_secrets(check, sys.argv[2])
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    sys.exit(1 if check.failed else 0)


if __name__ == "__main__":
    main()
