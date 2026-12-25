"""Drives install.sh's questions through a real terminal and checks what it hands to
oxarium-install. Runs inside the test container (tests/run.sh); the release is a stub whose
oxarium-install records its arguments and the secret files it was given."""

import json
import os
import pty
import re
import select
import subprocess
import sys
import time

FAILS = []


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


class Term:
    def __init__(self, argv, env):
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.execvpe(argv[0], argv, env)
        self.buf = b""

    def expect(self, pattern, timeout=20):
        rx = re.compile(pattern.encode(), re.S)
        end = time.time() + timeout
        while time.time() < end:
            m = rx.search(self.buf)
            if m:
                seen, self.buf = self.buf[: m.end()], self.buf[m.end():]
                return seen.decode(errors="replace")
            r, _, _ = select.select([self.fd], [], [], 0.2)
            if r:
                try:
                    data = os.read(self.fd, 4096)
                except OSError:
                    break
                if not data:
                    break
                self.buf += data
        raise SystemExit(f"timeout waiting for {pattern!r}; output so far:\n{self.buf.decode(errors='replace')}")

    def send(self, line):
        os.write(self.fd, line.encode() + b"\r")

    def rest(self):
        out = b""
        while True:
            try:
                r, _, _ = select.select([self.fd], [], [], 5)
                if not r:
                    break
                data = os.read(self.fd, 4096)
                if not data:
                    break
                out += data
            except OSError:
                break
        _, status = os.waitpid(self.pid, 0)
        return (self.buf + out).decode(errors="replace"), os.waitstatus_to_exitcode(status)


SECRETS = {
    "admin": "correct horse battery 9",
    "smtp": "p@ss:w/rd é",
    "s3": "S3SECRETs3secret/+=",
    "gh": "ghsecret123",
    "tg": "123456:AAbb_cc-DD",
}


def server(own, seen=""):
    """This machine as the installer sees it: its own address, the one others see (behind address
    translation), and the DNS: nip.io's names, and a domain whose console leads elsewhere too."""
    fakes = {
        "ip": f'''case "$*" in
  "-4 route get 1.1.1.1") echo "1.1.1.1 via 203.0.113.1 dev eth0 src {own} uid 0" ;;
  *) echo "2: eth0    inet {own}/24 brd 203.0.113.255 scope global eth0" ;;
esac''',
        "getent": f'''case "$2" in
  *.nip.io) echo "$2" | sed -E 's/.*[^0-9]([0-9]+)-([0-9]+)-([0-9]+)-([0-9]+)[.]nip[.]io$/\\1.\\2.\\3.\\4 STREAM/' ;;
  localhost) echo "127.0.0.1 STREAM localhost" ;;
  *:* | [0-9]*.[0-9]*.[0-9]*.[0-9]*) echo "$2 STREAM $2" ;;
  *) echo "{seen or own} STREAM $2" ;;
esac
case "$2" in console.example.org) echo "192.0.2.9 STREAM"; echo "2001:db8::9 STREAM" ;; esac''',
        # The echo service is all that the installer asks for here.
        "curl": f'case "$*" in *https://1.1.1.1/cdn-cgi/trace) printf "h=1.1.1.1\\nip={seen}\\n" ;; *) exit 7 ;; esac',
    }
    for name, script in fakes.items():
        with open(f"/usr/local/bin/{name}", "w") as f:
            f.write("#!/bin/sh\n" + script + "\n")
        os.chmod(f"/usr/local/bin/{name}", 0o755)


def record():
    """What oxarium-install was called with: the arguments, one option's value, the secret files."""
    rec = json.load(open("/out/record.json"))
    os.remove("/out/record.json")
    a = rec["args"]
    return a, lambda flag: a[a.index(flag) + 1] if flag in a else None, rec["files"]


class Install:
    """install.sh in a terminal, answered step by step."""

    def __init__(self, rel="/rel", **env):
        self.t = Term(["sh", "/src/install.sh", "--from", rel], dict(os.environ, **env))
        self.seen = []

    def step(self, prompt, answer):
        said = self.t.expect(prompt)
        self.seen.append(said)
        self.t.send(answer)
        return said.replace("\r", "")

    def account(self, email="ada@example.org"):
        self.step(r"Email: ", email)
        self.step(r"Name \[[^\]]*\]: ", "")
        self.step(r"not shown\): ", SECRETS["admin"])
        self.step(r"Again: ", SECRETS["admin"])
        self.step(r"First workspace .*?\[[^\]]*\]: ", "")

    def end(self):
        out, code = self.t.rest()
        return "".join(self.seen) + out, code

    def leave(self):
        os.write(self.t.fd, b"\x03")
        self.t.rest()


def shortest():
    # Enter for everything but the account.
    server("203.0.113.5")
    i = Install()
    menu = i.step(r"How should people reach this server\?.*?Choose \[1\]: ", "")
    check("1) At its address: https://203.0.113.5 " in menu, "the server's address is filled in")
    check("2) At a free nip.io name: https://console.203-0-113-5.nip.io " in menu, "so is the name made of it")
    said = i.step(r"Email: ", "ada@example.org")
    check("https://web.apps.203-0-113-5.nip.io" in said and "does not answer" not in said, "it says where apps will be")
    i.step(r"Name \[ada\]: ", "")
    i.step(r"not shown\): ", SECRETS["admin"])
    i.step(r"Again: ", SECRETS["admin"])
    i.step(r"First workspace .*?\[ada\]: ", "")
    i.step(r"Set any of it up now\?.*?\[y/N\]: ", "")
    summary = i.step(r"Install now\? \[Y/n\]: ", "")
    shown, code = i.end()
    check(code == 0, f"address, Enter, account, Enter: exits 0 (got {code})")
    check("https://203.0.113.5\n" in summary and "https://<name>.apps.203-0-113-5.nip.io" in summary, "the summary names both hosts")
    check("letsencrypt.org/repository" in summary and "ada@example.org" in summary, "and Let's Encrypt's terms with the contact")
    check("Backups:    on this server, 3 days back (a bucket elsewhere survives its loss)" in summary, "and where the backups are")
    check(SECRETS["admin"] not in shown, "the password never shows")
    a, val, _ = record()
    check(val("--console-host") == "203.0.113.5" and val("--domain") == "203-0-113-5.nip.io", "console at the address, apps below nip.io")
    check(val("--tls") == "self-signed" and val("--acme-email") == "ada@example.org", "Let's Encrypt with the admin's address as contact")
    check(val("--admin-name") == "ada" and val("--workspace-name") == "ada", "name and workspace from the e-mail address")
    check(val("--analytics") == "embedded" and not any(x.startswith(("--s3-", "--smtp-", "--public-")) or "oauth" in x for x in a),
          "nothing optional, and no public address beside the server's own")
    check("--own-storage" in a and "--local-s3" not in a, "backups and logs in the server's own storage")

    # A release from before that storage: nothing by itself, as it was.
    i = Install("/old")
    i.step(r"Choose \[1\]: ", "")
    i.account()
    i.step(r"Set any of it up now\?.*?\[y/N\]: ", "")
    summary = i.step(r"Install now\? \[Y/n\]: ", "")
    _, code = i.end()
    a, val, _ = record()
    check(code == 0 and "no backups and no app logs" in summary and "--own-storage" not in a and "--local-s3" not in a,
          "a release without a storage of its own: Enter means no backups yet, and the summary says so")


def interactive():
    # A domain of one's own and everything optional.
    server("203.0.113.5")
    i = Install()
    step, seen = i.step, i.seen
    step(r"Choose \[1\]: ", "3")
    step(r"Domain \(e\.g\. example\.com\): ", "not a domain")
    step(r"not a DNS name\.\s+Domain .*?: ", "203.0.113.5")
    step(r"not a DNS name\.\s+Domain .*?: ", "https://Console.Example.NET/")
    step(r"Email: ", "not-an-email")
    step(r"Not an email address\.\s+Email: ", "admin@example.org")
    step(r"Name \[admin\]: ", "Ada Admin")
    step(r"not shown\): ", "short")
    step(r"Again: ", "short")
    step(r"At least 10 characters.*?not shown\): ", SECRETS["admin"])
    step(r"Again: ", "different one!!")
    step(r"They differ; once more\.\s+Password.*?not shown\): ", SECRETS["admin"])
    step(r"Again: ", SECRETS["admin"])
    step(r"First workspace .*?\[Ada Admin\]: ", "")
    step(r"How should the console and apps get certificates\?.*?Choose \[1\]: ", "")
    step(r"Set any of it up now\?.*?\[y/N\]: ", "y")
    step(r"Set up an SMTP server now\? \[y/N\]: ", "y")
    step(r"SMTP host: ", "smtp.example.org")
    step(r"Port .*?\[587\]: ", "")
    step(r"User \(empty: none\): ", "mailer@example.org")
    step(r"Password \(not shown\): ", SECRETS["smtp"])
    step(r"From address .*?: ", "")
    asked = step(r"Where should backups go\?.*?Choose \[1\]: ", "2")
    check("1) On this server: any time in the last 3 days, lost with the server" in asked
          and "survives the loss of the server" in asked and "3)" not in asked, "two places for the backups, and what each means")
    step(r"Endpoint URL .*?\): ", "acct.r2.cloudflarestorage.com")
    step(r"starts with https://.*?Endpoint URL .*?\): ", "http://1.1.1.1:9000")
    step(r"1\.1\.1\.1 is on the internet and needs https://.*?Endpoint URL .*?\): ", "https://acct.r2.cloudflarestorage.com")
    step(r"Region \[auto\]: ", "")
    step(r"Bucket: ", "backups")
    step(r"Access key id: ", "AKID1")
    step(r"Secret access key \(not shown\): ", SECRETS["s3"])
    step(r"Prefix inside the bucket .*?: ", "oxa/")
    step(r"Path-style addressing .*?\[y/N\]: ", "")
    step(r"GitHub or Google\? \[y/N\]: ", "y")
    step(r"GitHub \(create an OAuth app; callback https://console\.example\.net/v1/auth/oauth/github/callback\)\? \[y/N\]: ", "y")
    step(r"GitHub client id: ", "Iv1.abc")
    step(r"GitHub client secret \(not shown\): ", SECRETS["gh"])
    step(r"Google .*?\[y/N\]: ", "n")
    step(r"Telegram .*?\[y/N\]: ", "y")
    step(r"Bot token \(not shown\): ", "nonsense")
    step(r"does not look like a bot token.*?Bot token \(not shown\): ", SECRETS["tg"])
    step(r"Bot username \(without @\): ", "@oxa_alerts_bot")
    step(r"Choose \[1\]: ", "2")
    summary = step(r"Install now\? \[Y/n\]: ", "")
    transcript, code = i.end()
    check(code == 0, f"interactive install exits 0 (got {code})")
    for name, value in SECRETS.items():
        check(value not in transcript, f"the {name} secret never shows on the terminal")
    check("https://console.example.net\n" in summary and "admin@example.org (password set)" in summary, "summary names console and account")
    check("Analytics:  full" in summary and "GitHub" in summary and "@oxa_alerts_bot" in summary, "summary lists the options")
    check("Backups:    backups at https://acct.r2.cloudflarestorage.com" in summary, "and the bucket")
    a, val, files = record()
    check(a[0] == "install", "oxarium-install install is called")
    check(val("--domain") == "example.net" and val("--console-host") == "console.example.net",
          "the console's address typed as the domain: the domain is what it stands in, lowercased")
    check(val("--tls") == "self-signed" and val("--acme-email") == "admin@example.org", "Let's Encrypt = self-signed fallback + ACME")
    check(val("--admin-email") == "admin@example.org" and val("--admin-name") == "Ada Admin", "admin flags")
    check(val("--workspace-name") == "Ada Admin", "workspace default")
    check(val("--mail-from") == "Oxarium <no-reply@example.net>", "mail-from default, one argument with spaces")
    check(val("--s3-prefix") == "oxa/" and "--s3-path-style" not in a, "s3 prefix, no path style")
    check("--own-storage" not in a, "and nothing on the server beside the bucket")
    check(val("--telegram-bot-username") == "oxa_alerts_bot", "@ stripped from the bot username")
    check(val("--analytics") == "full", "analytics full")
    check(val("--from") == "/rel", "release dir passed")
    for name, value in SECRETS.items():
        check(all(value not in x for x in a), f"the {name} secret is not on the command line")
    for flag in ("--admin-password-file", "--smtp-url-file", "--s3-secret-access-key-file",
                 "--github-oauth-client-secret-file", "--telegram-bot-token-file"):
        f = files.get(flag)
        check(f is not None and f["mode"] == "0600", f"{flag} is a 0600 file")
        check(f is not None and f["dir_mode"] == "0700" and f["path"].startswith("/run/oxarium-setup."), f"{flag} sits in a 0700 dir under /run")
    check(files["--admin-password-file"]["content"] == SECRETS["admin"] + "\n", "admin password written as typed")
    check(files["--smtp-url-file"]["content"] == "smtp://mailer%40example.org:p%40ss%3Aw%2Frd%20%C3%A9@smtp.example.org:587\n",
          "SMTP URL percent-encodes user and password")
    check(files["--s3-secret-access-key-file"]["content"] == SECRETS["s3"] + "\n", "s3 secret as typed")
    check(not any(n.startswith("oxarium-setup.") for n in os.listdir("/run")), "the setup directory is removed afterwards")


def unattended():
    os.makedirs("/secrets", exist_ok=True)
    with open("/secrets/pw", "w") as f:
        f.write(SECRETS["admin"] + "\n")
    with open("/secrets/s3", "w") as f:
        f.write(SECRETS["s3"])
    server("203.0.113.5")

    def run(*more, rel="/rel", yes=("--yes",), **env):
        return subprocess.run(["sh", "/src/install.sh", *yes, "--from", rel, *more], env=dict(os.environ, **env),
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, start_new_session=True)

    account = {"OXARIUM_ADMIN_EMAIL": "root@example.net", "OXARIUM_ADMIN_PASSWORD_FILE": "/secrets/pw"}
    p = run(OXARIUM_DOMAIN="203.0.113.5", **account)
    check(p.returncode == 0, f"--yes install exits 0 without a terminal ({p.returncode}: {p.stderr[-300:]})")
    a, val, _ = record()
    check(val("--console-host") == "203.0.113.5" and val("--domain") == "203-0-113-5.nip.io", "OXARIUM_DOMAIN=<address>: the console is there")
    check(val("--acme-email") == "root@example.net" and val("--admin-name") == "root", "contact and name from the account")
    check("--own-storage" in a, "backups on this server when nobody names a place")

    run(OXARIUM_DOMAIN="203-0-113-5.nip.io", OXARIUM_ACME_EMAIL="ops@example.net", OXARIUM_ADMIN_NAME="Root Person", **account)
    a, val, _ = record()
    check(val("--console-host") == "console.203-0-113-5.nip.io" and val("--domain") == "203-0-113-5.nip.io", "OXARIUM_DOMAIN=<name>.nip.io")
    check(val("--acme-email") == "ops@example.net" and val("--admin-name") == "Root Person", "contact and name as given")

    for lan in ("192.168.1.10", "192-168-1-10.nip.io"):
        run(OXARIUM_DOMAIN=lan, **account)
        a, val, _ = record()
        check(val("--tls") == "self-signed" and "--acme-email" not in a, f"{lan}: Let's Encrypt cannot look into a private network")

    p = run(**account)
    check(p.returncode != 0 and "set OXARIUM_DOMAIN: 203.0.113.5 " in p.stderr and " 203-0-113-5.nip.io " in p.stderr,
          "without OXARIUM_DOMAIN it names what to set, with this server's address")
    p = run(OXARIUM_DOMAIN="nonsense", **account)
    check(p.returncode != 0 and "neither an IPv4 address nor a DNS name" in p.stderr, "OXARIUM_DOMAIN=nonsense is refused")
    p = run(OXARIUM_DOMAIN="x.example")
    check(p.returncode != 0 and "OXARIUM_ACME_EMAIL" in p.stderr, "Let's Encrypt needs a contact")
    google = {"OXARIUM_GOOGLE_OAUTH_CLIENT_ID": "g", "OXARIUM_GOOGLE_OAUTH_CLIENT_SECRET_FILE": "/secrets/s3"}
    p = run(OXARIUM_DOMAIN="203.0.113.5", **google, **account)
    check(p.returncode != 0 and "OXARIUM_DOMAIN=203-0-113-5.nip.io" in p.stderr, "Google sign-in with a console at an address is refused, with what to set")

    p = run(rel="/old", OXARIUM_DOMAIN="203.0.113.5", **account)
    a, val, _ = record()
    check("--console-host" not in a and "goes to https://console.203-0-113-5.nip.io" in p.stderr,
          "a release that knows no console at an address gets the name, and that is said")
    check("--own-storage" not in a and "--local-s3" not in a and "databases run without backups" in p.stderr,
          "one without a storage of its own gets none by itself, and that is said")

    server("10.0.0.4", seen="198.51.100.7")
    run(OXARIUM_DOMAIN="198.51.100.7", **account)
    a, val, _ = record()
    check(val("--public-address") == "198.51.100.7" and val("--console-host") == "198.51.100.7", "behind address translation it is told the address that others see")
    server("203.0.113.5")

    s3 = {"OXARIUM_S3_ENDPOINT": "https://s3.example.net", "OXARIUM_S3_BUCKET": "b", "OXARIUM_S3_ACCESS_KEY_ID": "k",
          "OXARIUM_S3_SECRET_ACCESS_KEY_FILE": "/secrets/s3", "OXARIUM_S3_PATH_STYLE": "true"}
    own = {"OXARIUM_DOMAIN": "box.example.net", "OXARIUM_TLS": "self-signed", **account}
    p = run("--", "--advertise-address", "10.1.2.3", **s3, **own)
    a, val, _ = record()
    check(val("--advertise-address") == "10.1.2.3", "options after -- reach oxarium-install")
    check("--s3-path-style" in a and "--acme-email" not in a, "path style on, no ACME with self-signed")
    check(val("--s3-bucket") == "b" and "--own-storage" not in a, "a bucket, and nothing on the server beside it")
    check(SECRETS["admin"] not in p.stdout + p.stderr, "no secret in the output")
    for plain, fine in (("http://10.0.0.5:9000", True), ("http://[fd00::5]:9000", True), ("http://localhost:9000", True),
                        ("http://1.1.1.1:9000", False), ("http://[2606:4700::1111]:9000", False), ("s3.example.net", False)):
        p = run(**{**s3, "OXARIUM_S3_ENDPOINT": plain}, **own)
        if fine:
            a, val, _ = record()
            check(p.returncode == 0 and val("--s3-endpoint") == plain, f"a bucket at {plain} is taken")
        else:
            check(p.returncode != 0 and "OXARIUM_S3_ENDPOINT: " in p.stderr and "https://" in p.stderr
                  and not os.path.exists("/out/record.json"), f"a bucket at {plain} is refused before anything is installed")
    p = run(OXARIUM_S3="local", **own)
    a, val, _ = record()
    check(p.returncode == 0 and "--own-storage" in a and not any(x.startswith("--s3-") for x in a),
          "OXARIUM_S3=local asks for the server's own storage and no bucket")
    run(rel="/old", OXARIUM_S3="local", **own)
    a, val, _ = record()
    check("--local-s3" in a and "--own-storage" not in a, "a release without a storage of its own keeps them with Garage")
    run(OXARIUM_S3="off", **own)
    a, val, _ = record()
    check(not any(x.startswith("--s3-") or x in ("--own-storage", "--local-s3") for x in a), "OXARIUM_S3=off: none")
    for word in ("local", "off"):
        p = run(OXARIUM_S3=word, OXARIUM_S3_ENDPOINT="https://s3.example.net", **own)
        check(p.returncode != 0 and "not both" in p.stderr, f"OXARIUM_S3={word} with an endpoint is refused")
    p = run(OXARIUM_S3="on", **own)
    check(p.returncode != 0 and "OXARIUM_S3 is local" in p.stderr, "another word is refused, with the two it takes")
    p = run(yes=())
    check(p.returncode != 0 and "no terminal to ask on" in p.stderr, "without a terminal and without --yes it refuses")


def container():
    fake = "/usr/local/bin/systemd-detect-virt"
    with open(fake, "w") as f:
        f.write('#!/bin/sh\n[ "$1" = --container ] && echo lxc\n')
    os.chmod(fake, 0o755)
    out, code = Term(["sh", "/src/install.sh"], dict(os.environ)).rest()
    os.remove(fake)
    check(code != 0 and "is a container (lxc)" in out and "KVM" in out, "a container is refused, and why is said")
    check("reach this server" not in out and not os.path.exists("/out/record.json"), "before any question")


def names():
    # A free name.
    server("203.0.113.5")
    i = Install()
    i.step(r"Choose \[1\]: ", "2")
    i.account()
    i.step(r"Set any of it up now\?.*?\[y/N\]: ", "")
    summary = i.step(r"Install now\? \[Y/n\]: ", "")
    i.end()
    a, val, _ = record()
    check("https://console.203-0-113-5.nip.io\n" in summary and val("--console-host") == "console.203-0-113-5.nip.io"
          and val("--domain") == "203-0-113-5.nip.io", "nip.io: console, apps and sign-in pages below the name")

    # Behind address translation the server asks what others see, and lets the person correct it.
    server("10.0.0.4", seen="198.51.100.7")
    i = Install()
    menu = i.step(r"Choose \[1\]: ", "")
    check("https://198.51.100.7 " in menu, "behind address translation: the address that others see is offered")
    said = i.step(r"Address people reach it at \[198\.51\.100\.7\]: ", "198.51.100")
    check("knows only 10.0.0.4" in said, "and why it asks is said")
    i.step(r"not an IPv4 address\.\s+Address .*?: ", "")
    i.account()
    i.step(r"Set any of it up now\?.*?\[y/N\]: ", "")
    i.step(r"Install now\? \[Y/n\]: ", "")
    i.end()
    a, val, _ = record()
    check(val("--console-host") == "198.51.100.7" and val("--public-address") == "198.51.100.7", "Enter takes it")

    i = Install()
    i.step(r"Choose \[1\]: ", "")
    i.step(r"Address people reach it at .*?: ", "10.0.0.4")
    i.account()
    i.step(r"Set any of it up now\?.*?\[y/N\]: ", "")
    summary = i.step(r"Install now\? \[Y/n\]: ", "")
    i.end()
    a, val, _ = record()
    check("self-signed" in summary and "--acme-email" not in a and val("--console-host") == "10.0.0.4",
          "a private network's address: self-signed, Let's Encrypt cannot look there")

    # A domain of one's own: what its records lead to.
    server("203.0.113.5")
    i = Install(OXARIUM_DOMAIN="example.org")
    i.step(r"Choose \[3\]: ", "")
    i.step(r"Domain .*?\[example\.org\]: ", "")
    said = i.step(r"Email: ", "")
    i.leave()
    check("console.example.org -> 192.0.2.9 2001:db8::9 203.0.113.5 (this server)\n" in said,
          "each address of a name is shown, the server's own marked")
    check("*.apps.example.org -> 203.0.113.5 (this server)\n" in said, "a name that leads here alone")
    check("lead to another machine too" in said, "a second record that leads elsewhere is pointed out")
    check("leave AAAA records out" in said, "so are AAAA records")
    server("10.0.0.4", seen="198.51.100.7")
    i = Install()
    i.step(r"Choose \[1\]: ", "3")
    i.step(r"Domain .*?: ", "example.net")
    said = i.step(r"Email: ", "")
    i.leave()
    check("console.example.net -> 198.51.100.7 (this server)\n" in said and "not this server's" not in said,
          "behind address translation the public address is this server's")


def refused():
    open("/out/refuse", "w").close()
    out, code = Term(["sh", "/src/install.sh", "--from", "/rel"], dict(os.environ)).rest()
    os.remove("/out/refuse")
    check(code != 0 and "port 80 is taken" in out, "a server that the release's checks refuse: the reason is shown")
    check("reach this server" not in out and not os.path.exists("/out/record.json"), "before any question, and nothing is installed")


def restore():
    key = "OXR1-ABCDE-FGHIJ-KLMNO"

    server("10.0.0.4", seen="198.51.100.7")

    def start():
        return Term(["sh", "/src/install.sh", "restore", "--from", "/rel"], dict(os.environ))

    open("/out/refuse", "w").close()
    out, code = start().rest()
    os.remove("/out/refuse")
    check(code != 0 and "port 80 is taken" in out and "Recovery key" not in out,
          "a server that the release's checks refuse: said before the key is asked for")
    t = start()
    seen = []

    def step(prompt, answer):
        seen.append(t.expect(prompt))
        t.send(answer)
    step(r"Recovery key \(OXR1-\.\.\., not shown\): ", key)
    step(r"Endpoint URL .*?\): ", "https://acct.r2.cloudflarestorage.com")
    step(r"Region \[auto\]: ", "")
    step(r"Bucket: ", "backups")
    step(r"Access key id: ", "AKID1")
    step(r"Secret access key \(not shown\): ", SECRETS["s3"])
    step(r"Prefix inside the bucket .*?: ", "oxa")
    step(r"Path-style addressing .*?\[y/N\]: ", "")
    out, code = t.rest()
    transcript = "".join(seen) + out
    check(code == 0, f"interactive restore exits 0 (got {code})")
    check(open("/out/preflight").read() == "restore\n", "the checks are those of a restore")
    check(key not in transcript and SECRETS["s3"] not in transcript, "neither the key nor the secret shows on the terminal")
    a, val, files = record()
    check(a[0] == "restore" and val("--from") == "/rel", "oxarium-install restore is called with the release")
    check(val("--s3-bucket") == "backups" and val("--s3-prefix") == "oxa" and "--s3-path-style" not in a, "the bucket as answered")
    check(val("--public-address") == "198.51.100.7", "and the address that others see, for names made of the old one")
    check(not any(key in x or SECRETS["s3"] in x for x in a), "no secret on the command line")
    for flag, content in (("--recovery-key-file", key), ("--s3-secret-access-key-file", SECRETS["s3"])):
        f = files.get(flag)
        check(f is not None and f["content"] == content + "\n" and f["mode"] == "0600" and f["dir_mode"] == "0700",
              f"{flag}: as typed, a 0600 file in a 0700 directory")
    check(not any(n.startswith("oxarium-setup.") for n in os.listdir("/run")), "the setup directory is removed afterwards")


def uninstall():
    t = Term(["sh", "/src/install.sh", "uninstall", "--purge"], dict(os.environ))
    t.expect(r"Type 'delete everything' to go on: ")
    t.send("yes")
    out, code = t.rest()
    check(code != 0 and "nothing removed" in out, "purge needs the exact phrase")
    check(not os.path.exists("/out/uninstalled"), "nothing was uninstalled")
    t = Term(["sh", "/src/install.sh", "uninstall", "--purge"], dict(os.environ))
    t.expect(r"Type 'delete everything' to go on: ")
    t.send("delete everything")
    out, code = t.rest()
    check(code == 0 and open("/out/uninstalled").read().strip() == "uninstall --purge", "purge runs after the phrase")


if __name__ == "__main__":
    {"container": container, "refused": refused, "shortest": shortest, "names": names, "interactive": interactive,
     "unattended": unattended, "restore": restore, "uninstall": uninstall}[sys.argv[1]]()
    sys.exit(1 if FAILS else 0)
