#!/usr/bin/env python3
"""The install as a person types it (real.sh), and what real.sh asks the console afterwards.

  real.py install TRANSCRIPT -- COMMAND...
        runs COMMAND (ssh -tt to the machine, `curl … | sudo sh`) in a terminal and answers
        install.sh's questions as a person does. With the console at the machine's own address: an
        e-mail address and the password, and Enter for all the rest. Otherwise the way in (a nip.io
        name or a domain, the public address of a machine behind address translation), the account,
        and yes to what is optional, with the first answer to each. Writes what the terminal showed to TRANSCRIPT
        (the password is never typed where it shows; checked) and exits with the installer's exit code.
  real.py signin-host STATE.json
        prints the first workspace's sign-in host (<slug>.auth.<domain>)
  real.py dns NAME
        prints the IPv4 address that the run's DNS server (127.0.0.1:8053) gives for NAME

env: DOMAIN, CONSOLE (the console's host), ADMIN_EMAIL, ADMIN_PASSWORD_FILE, for a machine behind address
translation NAT=1 and PUBLIC_ADDRESS (and for signin-host as drive.py: CA)
"""

import importlib.util
import os
import select
import sys
import time

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import drive  # noqa: E402 - the gate's own client, beside this file

# The terminal driver of the installer's container test (tests/drive.py).
_spec = importlib.util.spec_from_file_location("terminal", os.path.join(here, "..", "drive.py"))
terminal = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(terminal)


def drain(t, seconds):
    """Everything the terminal shows until the command ends (EOF), then its exit code."""
    end = time.time() + seconds
    while time.time() < end:
        r, _, _ = select.select([t.fd], [], [], 1)
        if not r:
            continue
        try:
            data = os.read(t.fd, 65536)
        except OSError:
            break
        if not data:
            break
        t.buf += data
    _, status = os.waitpid(t.pid, 0)
    return t.buf.decode(errors="replace"), os.waitstatus_to_exitcode(status)


def install(transcript_path, command):
    password = open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip()
    domain, nat = os.environ["DOMAIN"], os.environ.get("NAT")
    way = "1" if drive.CONSOLE[-1].isdigit() else "2" if domain.endswith(".nip.io") else "3"
    enter = way == "1" and not nat   # as short as it gets
    t = terminal.Term(command, dict(os.environ))
    seen = []

    def step(prompt, answer, timeout=60):
        seen.append(t.expect(prompt, timeout))
        t.send(answer)

    code = 1
    try:
        step(r"How should people reach this server\?.*?Choose \[1\]: ", "" if way == "1" else way, timeout=300)
        if way == "3":
            step(r"Domain \(e\.g\. example\.com\): ", domain)
        elif nat:
            step(r"Address people reach it at ?(\[[0-9.]+\])?: ", os.environ["PUBLIC_ADDRESS"])
        step(r"Your account.*?Email: ", os.environ["ADMIN_EMAIL"])
        step(r"Name \[[^\]]+\]: ", "" if enter else "Site Owner")
        step(r"not shown\): ", password)
        step(r"Again: ", password)
        step(r"First workspace [^\[]*\[[^\]]+\]: ", "" if enter else "Site")
        if way == "3":
            step(r"How should the console and apps get certificates\?.*?Choose \[1\]: ", "")
        step(r"Set any of it up now\?.*?\[y/N\]: ", "" if enter else "y")
        if not enter:
            step(r"Set up an SMTP server now\? \[y/N\]: ", "")
            step(r"Where should backups go\?.*?Choose \[1\]: ", "1")
            step(r"GitHub or Google\? \[y/N\]: ", "")
            step(r"Telegram.*?\[y/N\]: ", "")
            step(r"Web analytics for your apps:.*?Choose \[1\]: ", "")
        step(r"Backups: +on this server, 3 days back .*?Install now\? \[Y/n\]: ", "")
        rest, code = drain(t, 1800)
    except SystemExit as stuck:   # a question that did not come: what the terminal showed so far
        rest = str(stuck)
    shown = "".join(seen) + rest
    leaked = password in shown
    with open(transcript_path, "w") as f:
        f.write(shown.replace(password, "<password>").replace("\r\n", "\n"))
    if leaked:
        print("the admin password showed on the terminal", file=sys.stderr)
        sys.exit(1)
    sys.exit(code)


def signin_host(state_path):
    import json

    state = json.load(open(state_path))
    password = open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip()
    owner = drive.sign_in(os.environ["ADMIN_EMAIL"], password, state["totp_secret"])
    slug = next(w["slug"] for w in owner.call("GET", "/v1/me")["workspaces"] if w["id"] == state["workspace"])
    print(f"{slug}.auth.{drive.DOMAIN}")


def dns(name):
    import socket
    import struct

    labels = b"".join(bytes([len(label)]) + label.encode() for label in name.split("."))
    query = struct.pack(">6H", 1, 0x0100, 1, 0, 0, 0) + labels + b"\0" + struct.pack(">2H", 1, 1)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(2)
        s.sendto(query, ("127.0.0.1", 8053))
        answer = s.recv(512)
    # After the header and the question: the first answer's name (labels, or a pointer), ten bytes, its data.
    at = 12 + len(labels) + 1 + 4
    while at < len(answer) and 0 < answer[at] < 192:
        at += answer[at] + 1
    at += 2 if at < len(answer) and answer[at] else 1
    if struct.unpack(">H", answer[6:8])[0] < 1 or answer[at : at + 2] != b"\0\1":
        sys.exit(f"no address for {name}")
    print(".".join(map(str, answer[at + 10 : at + 14])))


def main():
    if len(sys.argv) >= 5 and sys.argv[1] == "install" and sys.argv[3] == "--":
        install(sys.argv[2], sys.argv[4:])
    elif len(sys.argv) == 3 and sys.argv[1] == "signin-host":
        signin_host(sys.argv[2])
    elif len(sys.argv) == 3 and sys.argv[1] == "dns":
        dns(sys.argv[2])
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
