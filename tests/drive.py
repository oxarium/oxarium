"""Drives install.sh's questions through a real terminal and checks what it hands to
oxarium-install. Runs inside the test container (tests/run.sh); the release is a stub whose
oxarium-install records its arguments and the secret files it was given."""

import json
import os
import pty
import re
import select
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


def interactive():
    env = dict(os.environ, OXARIUM_ACME_EMAIL="ops@example.org")
    t = Term(["sh", "/src/install.sh", "--from", "/rel"], env)
    seen = []
    def step(prompt, answer):
        seen.append(t.expect(prompt))
        t.send(answer)
    step(r"Domain \(e\.g\. example\.com\): ", "Example.ORG")
    step(r"Choose \[1\]: ", "1")
    step(r"Email for Let's Encrypt notices \[ops@example\.org\]: ", "")
    step(r"Email: ", "not-an-email")
    step(r"Not an email address\.\s+Email: ", "admin@example.org")
    step(r"Your name: ", "Ada Admin")
    step(r"not shown\): ", "short")
    step(r"Again: ", "short")
    step(r"At least 10 characters.*?not shown\): ", SECRETS["admin"])
    step(r"Again: ", "different one!!")
    step(r"They differ; once more\.\s+Password.*?not shown\): ", SECRETS["admin"])
    step(r"Again: ", SECRETS["admin"])
    step(r"Name of the first workspace \[Ada Admin's workspace\]: ", "")
    step(r"Set up an SMTP server now\? \[y/N\]: ", "y")
    step(r"SMTP host: ", "smtp.example.org")
    step(r"Port .*?\[587\]: ", "")
    step(r"User \(empty: none\): ", "mailer@example.org")
    step(r"Password \(not shown\): ", SECRETS["smtp"])
    step(r"From address .*?: ", "")
    step(r"Choose \[1\]: ", "1")
    step(r"Endpoint URL .*?: ", "https://acct.r2.cloudflarestorage.com")
    step(r"Region \[auto\]: ", "")
    step(r"Bucket: ", "backups")
    step(r"Access key id: ", "AKID1")
    step(r"Secret access key \(not shown\): ", SECRETS["s3"])
    step(r"Prefix inside the bucket .*?: ", "oxa/")
    step(r"Path-style addressing .*?\[y/N\]: ", "")
    step(r"GitHub or Google\? \[y/N\]: ", "y")
    step(r"GitHub \(create an OAuth app; callback https://console\.example\.org/v1/auth/oauth/github/callback\)\? \[y/N\]: ", "y")
    step(r"GitHub client id: ", "Iv1.abc")
    step(r"GitHub client secret \(not shown\): ", SECRETS["gh"])
    step(r"Google .*?\[y/N\]: ", "n")
    step(r"Telegram .*?\[y/N\]: ", "y")
    step(r"Bot token \(not shown\): ", "nonsense")
    step(r"does not look like a bot token.*?Bot token \(not shown\): ", SECRETS["tg"])
    step(r"Bot username \(without @\): ", "@oxa_alerts_bot")
    step(r"Choose \[1\]: ", "2")
    summary = t.expect(r"Install now\? \[Y/n\]: ")
    t.send("")
    out, code = t.rest()
    transcript = "".join(seen) + summary + out
    check(code == 0, f"interactive install exits 0 (got {code})")
    for name, value in SECRETS.items():
        check(value not in transcript, f"the {name} secret never shows on the terminal")
    check("example.org" in summary and "admin@example.org (password set)" in summary, "summary names domain and admin")
    check("Analytics:  full" in summary and "GitHub" in summary and "@oxa_alerts_bot" in summary, "summary lists the options")
    rec = json.load(open("/out/record.json"))
    a = rec["args"]
    def val(flag):
        return a[a.index(flag) + 1] if flag in a else None
    check(a[0] == "install", "oxarium-install install is called")
    check(val("--domain") == "example.org", "domain lowercased")
    check(val("--tls") == "self-signed" and val("--acme-email") == "ops@example.org", "Let's Encrypt = self-signed fallback + ACME")
    check(val("--admin-email") == "admin@example.org" and val("--admin-name") == "Ada Admin", "admin flags")
    check(val("--workspace-name") == "Ada Admin's workspace", "workspace default")
    check(val("--mail-from") == "Oxarium <no-reply@example.org>", "mail-from default, one argument with spaces")
    check(val("--s3-prefix") == "oxa/" and "--s3-path-style" not in a, "s3 prefix, no path style")
    check(val("--telegram-bot-username") == "oxa_alerts_bot", "@ stripped from the bot username")
    check(val("--analytics") == "full", "analytics full")
    check(val("--from") == "/rel", "release dir passed")
    for name, value in SECRETS.items():
        check(all(value not in x for x in a), f"the {name} secret is not on the command line")
    files = rec["files"]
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
    env = dict(os.environ, OXARIUM_DOMAIN="box.example.net", OXARIUM_TLS="self-signed",
               OXARIUM_ADMIN_EMAIL="root@example.net", OXARIUM_ADMIN_NAME="Root Person",
               OXARIUM_ADMIN_PASSWORD_FILE="/secrets/pw", OXARIUM_S3_ENDPOINT="https://s3.example.net",
               OXARIUM_S3_BUCKET="b", OXARIUM_S3_ACCESS_KEY_ID="k", OXARIUM_S3_SECRET_ACCESS_KEY_FILE="/secrets/s3",
               OXARIUM_S3_PATH_STYLE="true")
    import subprocess
    p = subprocess.run(["sh", "/src/install.sh", "--yes", "--from", "/rel", "--", "--advertise-address", "10.1.2.3"],
                       env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, start_new_session=True)
    check(p.returncode == 0, f"--yes install exits 0 without a terminal ({p.returncode}: {p.stderr[-300:]})")
    a = json.load(open("/out/record.json"))["args"]
    check("--advertise-address" in a and "10.1.2.3" in a, "options after -- reach oxarium-install")
    check("--s3-path-style" in a and "--acme-email" not in a, "path style on, no ACME with self-signed")
    check(SECRETS["admin"] not in p.stdout + p.stderr, "no secret in the output")

    env = dict(os.environ, OXARIUM_DOMAIN="box.example.net", OXARIUM_TLS="self-signed",
               OXARIUM_ADMIN_EMAIL="root@example.net", OXARIUM_ADMIN_NAME="Root Person",
               OXARIUM_ADMIN_PASSWORD_FILE="/secrets/pw", OXARIUM_S3="local")
    p = subprocess.run(["sh", "/src/install.sh", "--yes", "--from", "/rel"],
                       env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, start_new_session=True)
    a = json.load(open("/out/record.json"))["args"]
    check(p.returncode == 0 and "--local-s3" in a and not any(x.startswith("--s3-") for x in a),
          "OXARIUM_S3=local asks for Garage and no bucket")
    p = subprocess.run(["sh", "/src/install.sh", "--yes", "--from", "/rel"],
                       env=dict(env, OXARIUM_S3_ENDPOINT="https://s3.example.net"),
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, start_new_session=True)
    check(p.returncode != 0 and "not both" in p.stderr, "OXARIUM_S3=local with an endpoint is refused")

    p = subprocess.run(["sh", "/src/install.sh", "--from", "/rel"], env=dict(os.environ),
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, start_new_session=True)
    check(p.returncode != 0 and "no terminal to ask on" in p.stderr, "without a terminal and without --yes it refuses")

    p = subprocess.run(["sh", "/src/install.sh", "--yes", "--from", "/rel"], env=dict(os.environ, OXARIUM_DOMAIN="x.example"),
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, start_new_session=True)
    check(p.returncode != 0 and "OXARIUM_ACME_EMAIL" in p.stderr, "--yes with Let's Encrypt needs the ACME email")


def container():
    fake = "/usr/local/bin/systemd-detect-virt"
    with open(fake, "w") as f:
        f.write('#!/bin/sh\n[ "$1" = --container ] && echo lxc\n')
    os.chmod(fake, 0o755)
    out, code = Term(["sh", "/src/install.sh"], dict(os.environ)).rest()
    os.remove(fake)
    check(code != 0 and "is a container (lxc)" in out and "KVM" in out, "a container is refused, and why is said")
    check("domain" not in out.lower() and not os.path.exists("/out/record.json"), "before any question")


def names():
    # What is said about the domain on a server whose own address is public, and what its names lead to.
    fakes = {
        "ip": '''case "$*" in
  "-4 route get 1.1.1.1") echo "1.1.1.1 via 203.0.113.1 dev eth0 src 203.0.113.5 uid 0" ;;
  *) echo "2: eth0    inet 203.0.113.5/24 brd 203.0.113.255 scope global eth0" ;;
esac''',
        "getent": '''echo "203.0.113.5 STREAM $2"
case "$2" in console.example.org) echo "192.0.2.9 STREAM"; echo "2001:db8::9 STREAM" ;; esac''',
    }
    for name, script in fakes.items():
        with open(f"/usr/local/bin/{name}", "w") as f:
            f.write("#!/bin/sh\n" + script + "\n")
        os.chmod(f"/usr/local/bin/{name}", 0o755)

    def said_about(domain):
        t = Term(["sh", "/src/install.sh", "--from", "/rel"], dict(os.environ))
        before = t.expect(r"Domain \(e\.g\. example\.com\) \[203-0-113-5\.sslip\.io\]: ")
        t.send(domain)
        after = t.expect(r"Choose \[1\]: ")
        os.write(t.fd, b"\x03")
        t.rest()
        return before.replace("\r", ""), after.replace("\r", "")

    before, said = said_about("")
    check("press Enter: 203-0-113-5.sslip.io leads here" in before, "no domain yet: a name made from the server's public address")
    check("console.203-0-113-5.sslip.io -> 203.0.113.5 (this server)\n" in said, "Enter takes it")
    _, said = said_about("203.0.113.5")
    check("this server is 203-0-113-5.sslip.io, which leads to 203.0.113.5." in said
          and "*.apps.203-0-113-5.sslip.io -> 203.0.113.5 (this server)\n" in said, "so does the address itself")
    _, said = said_about("example.org")
    check("console.example.org -> 192.0.2.9 2001:db8::9 203.0.113.5 (this server)\n" in said,
          "each address of a name is shown, the server's own marked")
    check("*.apps.example.org -> 203.0.113.5 (this server)\n" in said, "a name that leads here alone")
    check("lead to another machine too" in said, "a second record that leads elsewhere is pointed out")
    check("leave AAAA records out" in said, "so are AAAA records")
    for name in fakes:
        os.remove(f"/usr/local/bin/{name}")


def refused():
    open("/out/refuse", "w").close()
    out, code = Term(["sh", "/src/install.sh", "--from", "/rel"], dict(os.environ)).rest()
    os.remove("/out/refuse")
    check(code != 0 and "port 80 is taken" in out, "a server that the release's checks refuse: the reason is shown")
    check("Domain" not in out and not os.path.exists("/out/record.json"), "before any question, and nothing is installed")


def restore():
    key = "OXR1-ABCDE-FGHIJ-KLMNO"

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
    step(r"Bucket endpoint URL: ", "https://acct.r2.cloudflarestorage.com")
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
    rec = json.load(open("/out/record.json"))
    a, files = rec["args"], rec["files"]
    check(a[0] == "restore" and a[a.index("--from") + 1] == "/rel", "oxarium-install restore is called with the release")
    check(a[a.index("--s3-bucket") + 1] == "backups" and a[a.index("--s3-prefix") + 1] == "oxa" and "--s3-path-style" not in a,
          "the bucket as answered")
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
    {"container": container, "refused": refused, "names": names, "interactive": interactive, "unattended": unattended,
     "restore": restore, "uninstall": uninstall}[sys.argv[1]]()
    sys.exit(1 if FAILS else 0)
