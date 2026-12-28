#!/usr/bin/env python3
"""Ports of sandboxes on a server where each name needs a certificate of its own (real.sh, the word `sandboxes`).

  sandbox_names.py STATE.json RESULTS.jsonl ROOT.pem
        The first port that somebody asks for waits for a certificate with fifty names: the CA (ROOT.pem is its root)
        asks for each of them on port 80. Its address opens from outside, the next one needs no certificate, and when
        ten names are left the next fifty are ordered. Then all of the first fifty are given: their certificate stays
        for the one sandbox that still has a name out of it, and goes with that one.

One line per check in RESULTS.jsonl. Exits 0 when it got to its end, whatever the checks say. env: as drive.py
(CONSOLE, ADMIN_EMAIL, ADMIN_PASSWORD_FILE, CA, SSH_KEY, EDGE).
"""

import http.client
import json
import os
import socket
import ssl
import sys
import time

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import drive  # noqa: E402 - the gate's own client, beside this file
from check import Check  # noqa: E402

IN_ONE, LEFT, OF_ONE_SANDBOX = 50, 10, 8
SERVES = ["sh", "-c", "echo it is me > index.html && exec python3 -m http.server 8000 --bind 0.0.0.0"]


def platform(sql):
    """One value out of the control plane's own database."""
    psql = 'cd / && sudo -u postgres psql -XqAt -v ON_ERROR_STOP=1 -d oxarium -c "$1"'
    return drive.on_machine("sh", "-c", psql, "sh", sql)


def makes(owner, state):
    """A sandbox that runs. The first one of a server waits for its image."""
    asks = {"memory_mb": 128, "timeout_s": 900}
    box = owner.call("POST", f"/v1/environments/{state['environment']}/sandboxes", asks)["id"]

    def runs():
        now = owner.call("GET", f"/v1/sandboxes/{box}")
        if now["state"] == "ended":
            raise RuntimeError(f"the sandbox has ended: {now['end']} {now['detail']}")
        return now["state"] == "running"

    drive.wait("a sandbox", runs, 300, 1)
    return box


def opens(owner, box, port):
    """The name and the key of a port, how long that took, and how often the console wanted to be asked again."""
    begin, again = time.time(), 0
    while True:
        try:
            said = owner.call("POST", f"/v1/sandboxes/{box}/ports", {"port": port})
            return said["address"].removeprefix("https://"), said["key"], time.time() - begin, again
        except drive.Refused as refused:
            if refused.status != 409 or not refused.again or time.time() - begin > 90:
                raise
            print(f"port {port}: {refused}, once more in {refused.again} s", flush=True)
            again += 1
            time.sleep(min(refused.again, 30))


def visits(name, root, key=None):
    """What is read at a name, and all names in the certificate shown there, which has to be good for it."""
    trusts = ssl.create_default_context(cafile=root)
    visit = http.client.HTTPSConnection(name, timeout=70)
    raw = socket.create_connection((drive.EDGE, 443), timeout=20)
    visit.sock = trusts.wrap_socket(raw, server_hostname=name)
    raw.settimeout(70)
    names = [value for kind, value in visit.sock.getpeercert()["subjectAltName"] if kind == "DNS"]
    visit.request("GET", "/", headers={"x-oxarium-sandbox-key": key} if key else {})
    answer = visit.getresponse()
    return answer.status, answer.read().decode(errors="replace").strip(), names


def looks(check, owner, state, root):
    begin = time.time()
    box = makes(owner, state)
    print(f"a sandbox runs after {time.time() - begin:.1f} s", flush=True)
    owner.call("POST", f"/v1/sandboxes/{box}/commands", {"command": SERVES, "detach": True})

    name, key, took, again = opens(owner, box, 8000)
    check.note("the first port of a sandbox gets its address while the call waits (25 s at most)", again == 0,
               f"{took:.1f} s, asked again {again} times", took)
    status, text, names = drive.wait("the page", lambda: (seen := visits(name, root, key))[0] == 200 and seen, 30, 1)
    fits = text == "it is me" and len(set(names)) == IN_ONE and name in names
    check.note(f"it opens from outside with a certificate of the CA that has {IN_ONE} names, its own among them", fits,
               f"{status} {text!r}, {len(names)} names")
    status, _, _ = visits(name, root)
    check.note("without the key it reads as a name that does not exist", status == 404, status)
    second, _, took, again = opens(owner, box, 8001)
    at_once = again == 0 and took < 3 and second in names
    check.note("the next port has its address at once, out of the same certificate", at_once, f"{took:.2f} s")

    given, longest, waited = {name, second}, 0, 0
    while len(given) < IN_ONE + LEFT:
        other = makes(owner, state)
        for port in range(1, OF_ONE_SANDBOX + 1):
            one, _, took, again = opens(owner, other, port)
            given.add(one)
            longest, waited = max(longest, took), waited + again
        owner.call("DELETE", f"/v1/sandboxes/{other}")
    check.note("the names go on: the next certificate is ordered before the last one is given", waited == 0,
               f"{len(given)} names, the longest call {longest:.1f} s, asked again {waited} times", longest)
    check.note("each name is given once, and all of the first certificate before others", given > set(names), f"{len(given)} names")

    many = "SELECT count(*) FROM certificates WHERE origin = 'acme' AND cardinality(names) > 1"
    states = "SELECT string_agg(state, ' ' ORDER BY state) FROM sandbox_names"
    time.sleep(70)  # the minute job has been there
    said = (platform(states), platform(many), visits(name, root, key)[0])
    check.note("a certificate stays as long as a sandbox has a name out of it", said == ("good good", "2", 200), said)
    owner.call("DELETE", f"/v1/sandboxes/{box}")
    ended = time.time()

    def gone():
        now = platform(states), platform(many)
        return now == ("good over", "1"), now

    check.until("and goes when that one has ended", ended, 90, gone)
    left = tuple(platform(f"SELECT count(*) FROM {table} WHERE hostname LIKE 'sbx-%'") for table in ("acme_challenges", "acme_orders"))
    check.note("nothing is left of the orders", left == ("0", "0"), left)


def main(state_path, results, root):
    check, state = Check(results), json.load(open(state_path))
    password = open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip()
    try:
        looks(check, drive.sign_in(os.environ["ADMIN_EMAIL"], password, state["totp_secret"]), state, root)
    except Exception as error:  # noqa: BLE001 - it is a result too
        check.note("ports of sandboxes: looked at to the end", False, f"{type(error).__name__}: {error}")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    main(*sys.argv[1:])
