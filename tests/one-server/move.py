#!/usr/bin/env python3
"""A server that is installed already gets a domain, and goes back (real.sh, the word `move` in TROUBLE).

  move.py refused STATE.json RESULTS.jsonl
        `oxarium-install domain` for names that lead nowhere (nowhere.test) or somewhere else (elsewhere.test)
        changes nothing; when the control plane does not take the new names, the ones before come back
  move.py there STATE.json RESULTS.jsonl DOMAIN OXA
        the command typed in a terminal, while people use the server at the names before; then what the
        new names answer, and the ones before: an app whose image is in the server's own registry (pushed
        with OXA, the command-line tool) and one with a database, the console, sessions, tokens
  move.py back STATE.json RESULTS.jsonl DOMAIN
        the same command with the names before, without a question
  move.py names STATE.json DOMAIN CONSOLE
        prints the hosts that the checks call at DOMAIN

names.py answers for the names meanwhile. One line per check in RESULTS.jsonl; exits 0 when it got to its end,
whatever they say. env: as drive.py; DOMAIN and CONSOLE are the names the server was installed with.
"""

import contextlib
import importlib.util
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import real  # noqa: E402 - the terminal it types in
from check import Check  # noqa: E402

# The probes and the end user of the gate for a lost server; its `drive` is the one that is used here.
_spec = importlib.util.spec_from_file_location("recover", os.path.join(here, "..", "recover", "recover.py"))
recover = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(recover)
drive = recover.drive

SSH = ["ssh", "-i", os.environ.get("SSH_KEY", "key"), "-p", "2222", "-o", "StrictHostKeyChecking=no",
       "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR"]
PAGE = {"Sec-Fetch-Mode": "navigate", "Accept": "text/html"}   # what a browser says when somebody opens a page
PROBE, STOP = "real/move-probe.json", "real/move-probe.stop"
REFUSE = """CREATE FUNCTION one_server_refuse() RETURNS trigger LANGUAGE plpgsql AS
  $$ BEGIN RAISE EXCEPTION 'refused by the test'; END $$;
CREATE TRIGGER one_server_refuse BEFORE UPDATE OF names ON platform_installation
  FOR EACH ROW EXECUTE FUNCTION one_server_refuse();"""
REFUSE_NO_MORE = "DROP TRIGGER one_server_refuse ON platform_installation; DROP FUNCTION one_server_refuse();"


class Names:
    """Where people and programs reach the server: the console, the two apps, their API, the sign-in pages."""

    def __init__(self, state, domain, console=None):
        self.domain, self.host = domain, console or f"console.{domain}"
        self.console = f"https://{self.host}"
        self.app = f"https://web-{state['ref']}.apps.{domain}"
        self.api = f"https://{state['ref']}.apps.{domain}"
        self.signin = f"https://{state['slug']}.auth.{domain}"
        self.pushed = f"https://web-{state['pushed_ref']}.apps.{domain}" if state.get("pushed_ref") else None

    @contextlib.contextmanager
    def called(self):
        """Meanwhile the gates' clients call these names."""
        before = drive.DOMAIN, drive.CONSOLE
        drive.DOMAIN, drive.CONSOLE = self.domain, self.console
        recover.CONSOLE = self.console
        try:
            yield self
        finally:
            drive.DOMAIN, drive.CONSOLE = before
            recover.CONSOLE = drive.CONSOLE


class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


def ask(url, headers=None):
    """(status, where it leads, body) of one request; a redirect is an answer, no connection is status 0."""
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=drive.tls()), Stay)
    request = urllib.request.Request(url, headers={"User-Agent": drive.BROWSER, **(headers or {})})
    try:
        with opener.open(request, timeout=15) as answer:
            return answer.status, answer.headers.get("Location"), answer.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.headers.get("Location"), error.read().decode("utf-8", "replace")
    except OSError as error:
        return 0, None, str(error)


def platform(sql):
    """What the platform's own database answers."""
    return drive.on_machine("sh", "-c", 'cd / && sudo -u postgres psql -XAt -v ON_ERROR_STOP=1 -d oxarium -c "$1"',
                            "sh", sql)


def domain_command(*words):
    """(exit code, output) of `oxarium-install domain …` where nobody can be asked."""
    done = subprocess.run([*SSH, "debian@127.0.0.1", "sudo", "oxarium-install", "domain", *words],
                          capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)
    return done.returncode, done.stdout + done.stderr


def settings():
    return drive.on_machine(
        "sh", "-c", "sha256sum /etc/oxarium/backend.env /etc/oxarium/tls/*.pem /etc/oxarium-registry/config.yml; "
        "ls -d /etc/oxarium/names-before /etc/oxarium/backend.env.new")


def started():
    return drive.on_machine("systemctl", "show", "-P", "ExecMainStartTimestampMonotonic", "oxarium-backend")


def admin(state):
    return drive.sign_in(os.environ["ADMIN_EMAIL"], recover.admin_password(), state["totp_secret"])


def refused(check, state):
    was = settings(), started()
    for domain, why in (("nowhere.test", "no DNS record"), ("elsewhere.test", "leads to 192.0.2.7")):
        code, said = domain_command(domain, "--yes")
        check.note(f"a domain whose names have {why}: refused, nothing changed" if "record" in why else
                   "a domain that leads to another server: refused, nothing changed",
                   code != 0 and why in said and "nothing changed" in said and (settings(), started()) == was,
                   f"exit {code}: {said[-300:]}")
    # The control plane starts and cannot carry the names into its data.
    end_user_signs_up(state)
    recover.save(state_path(), state)
    platform(REFUSE)
    with people(check, "nobody noticed: the console, every sign-in, a signed-in user, the app"):
        since = time.time()
        code, said = domain_command(state["moved"], "--yes")
        took, same = time.time() - since, settings() == was[0]
        time.sleep(10)
    platform(REFUSE_NO_MORE)
    check.note("names that the control plane does not take: the ones before come back by themselves",
               code != 0 and "names from before" in said and same,
               f"exit {code}, settings {'as' if same else 'not as'} before: {said[-300:]}", took)


# ---------------------------------------------------------------- before the move


def end_user_signs_up(state):
    state["end_user_password"] = secrets.token_urlsafe(24)
    asked = drive.mailed_since()
    status, up = recover.end_user(state, "/auth/v1/signup",
                                  {"email": recover.END_USER, "password": state["end_user_password"]})
    if status == 200 and not (up or {}).get("access_token"):
        code = drive.wait("sign-up code", lambda: drive.newest_code(recover.END_USER, asked), seconds=60, every=1)
        status, up = recover.end_user(state, "/auth/v1/verify",
                                      {"email": recover.END_USER, "token": code, "type": "signup"})
    if status != 200:
        raise RuntimeError(f"sign-up: {status} {up}")


def docker_trusts(host):
    folder = f"/etc/docker/certs.d/{host}"
    subprocess.run(["sudo", "install", "-d", folder], check=True)
    subprocess.run(["sudo", "install", "-m", "0644", os.environ["CA"], f"{folder}/ca.crt"], check=True)


def deploy(state, owner, oxa, console, salt):
    """`oxa deploy` of a small app from a computer with Docker, through the server's own registry, and
    approved in the console."""
    shutil.copytree(os.path.join(here, "registry-app"), "moved-app", dirs_exist_ok=True)
    path = "moved-app/Dockerfile"
    text = open(path).read()
    text = re.sub(r"(?m)^ARG LAYER_MB=.*", "ARG LAYER_MB=1", re.sub(r"(?m)^ARG SALT=.*", f"ARG SALT={salt}", text))
    with open(path, "w") as f:
        f.write(text)
    env = dict(os.environ, OXA_TOKEN=state["deploy_token"], OXA_CA_FILE=os.environ["CA"], OXA_API_URL=console)
    done = subprocess.run([oxa, "--project", state["pushed_project"], "--env", "production", "--json",
                           "deploy", "--dir", "moved-app", "--wait", "--timeout", "20m"],
                          env=env, capture_output=True, text=True, timeout=900)
    try:
        held = json.loads(done.stdout)
    except ValueError:
        held = {}
    if held.get("status") != "awaiting_approval":
        raise RuntimeError(f"oxa deploy: exit {done.returncode}, {held.get('status')}: {done.stderr[-600:]}")
    asked = owner.call("GET", f"/v1/deployments/{held['id']}")
    owner.call("POST", f"/v1/approvals/{asked['approval_id']}/approve", {})

    def live():
        d = owner.call("GET", f"/v1/deployments/{held['id']}")
        if d["status"] in ("failed", "canceled", "superseded"):
            raise RuntimeError(f"deployment {d['status']}: {d.get('status_message')} {d.get('status_detail')}")
        return d["status"] == "ready"

    drive.wait("the pushed app's deployment", live, seconds=600)


def make_pushed(state, owner):
    project = owner.call("POST", f"/v1/workspaces/{state['workspace']}/projects", {"name": "Pushed"})
    envs = owner.call("GET", f"/v1/projects/{project['id']}/environments")["data"]
    state["pushed_project"], state["pushed_ref"] = project["id"], project["ref"]
    state["pushed_env"] = next(e["id"] for e in envs if e["kind"] == "production")
    state["deploy_token"] = owner.call(
        "POST", f"/v1/workspaces/{state['workspace']}/tokens",
        {"name": "moved", "scopes": ["deployments:write", "deployments:read", "projects:read"],
         "project_id": project["id"], "expires_in_days": 1})["token"]


def point(names):
    """The runner reaches these names at the machine's forwarded ports (an address needs no name)."""
    hosts = [url.split("//")[1] for url in (names.console, names.app, names.api, names.signin, names.pushed) if url]
    line = " ".join(["127.0.0.1", *(host for host in hosts if not host[-1].isdigit())])
    subprocess.run(["sudo", "tee", "-a", "/etc/hosts"], input=line + "\n", text=True, check=True,
                   stdout=subprocess.DEVNULL)


def says(url, salt):
    return ask(url + "/")[::2] == (200, f"registry app {salt}\n")


# ---------------------------------------------------------------- the move


@contextlib.contextmanager
def people(check, what):
    """Until the block ends, the console, sign-ins and an app are used at the names the server was installed with."""
    for leftover in (PROBE + ".started", STOP):
        with contextlib.suppress(FileNotFoundError):
            os.remove(leftover)
    probe = subprocess.Popen([sys.executable, "-I", "-B", recover.__file__, "probe", state_path(), PROBE, STOP],
                             stdout=subprocess.DEVNULL)
    drive.wait("the probes", lambda: os.path.exists(PROBE + ".started") or probe.poll() is not None, 180, 1)
    time.sleep(5)
    try:
        yield
    finally:
        open(STOP, "w").close()
        probe.wait(timeout=120)
    seen = json.load(open(PROBE))
    failed = {kind: v for kind, v in seen.items() if v["failed"] or not v["tries"]}
    tries = ", ".join(f"{kind} {v['tries']}" for kind, v in seen.items())
    check.note(what, len(seen) == 6 and not failed, json.dumps(failed) if failed else tries)


def state_path():
    return sys.argv[2]


def restarted(state):
    """Every app has started again: the environments that wait for it are none."""
    drive.wait("the apps' restarts", lambda: platform("SELECT cardinality(names_restart) FROM platform_installation") == "0",
               420, 2)


def there(check, state, domain, oxa):
    owner = admin(state)
    make_pushed(state, owner)
    recover.save(state_path(), state)
    before = Names(state, os.environ["DOMAIN"], os.environ["CONSOLE"])
    point(before)
    docker_trusts(before.host)
    since = time.time()
    deploy(state, owner, oxa, before.console, "one")
    check.until("an app whose image is in the server's own registry", since, 300,
                lambda: (says(before.pushed, "one"), ask(before.pushed + "/")))
    now = Names(state, domain)
    point(now)
    _, session = recover.end_user_sign_in(state)

    since = time.time()
    with people(check, "all the while the names before answered: the console, every sign-in, a signed-in user, the app"):
        t = real.terminal.Term([*SSH, "-tt", "debian@127.0.0.1", f"sudo oxarium-install domain {domain}"], dict(os.environ))
        shown, code = "", 1
        try:
            shown += t.expect(r"Move now\? \[Y/n\] ", 60)
            t.send("")
            rest, code = real.drain(t, 600)
            shown += rest
        except SystemExit as stuck:
            shown += str(stuck)
        took = time.time() - since
        with open("real/move.txt", "w") as f:
            f.write(shown.replace("\r\n", "\n"))
        check.note("`oxarium-install domain`, typed, one Enter: moved", code == 0 and now.console in shown,
                   f"exit {code}: {shown[-400:]}", took)
        if code != 0:
            raise RuntimeError("the server did not move")
        check.note("it says that the console has its certificate", f"{now.host} has its certificate" in shown, shown[-600:])
        restarted(state)
        check.note("the apps have started again, one environment after another", True, seconds=time.time() - since)
        time.sleep(10)
    at_the_new_names(check, state, before, now, session, "one")

    # A pipeline that nobody has changed yet: OXA_API_URL is the address before.
    docker_trusts(now.host)
    with now.called():
        owner = admin(state)
    since = time.time()
    try:
        with now.called():
            deploy(state, owner, oxa, before.console, "two")
        check.until("`oxa deploy` with the console's address before still deploys", since, 300,
                    lambda: (says(now.pushed, "two"), ask(now.pushed + "/")))
    except (RuntimeError, subprocess.SubprocessError) as error:
        check.note("`oxa deploy` with the console's address before still deploys", False, error)


def at_the_new_names(check, state, before, now, session, salt):
    with now.called():
        try:
            who = admin(state).call("GET", "/v1/me")
            check.note("the admin signs in to the console at its new name", bool(who.get("workspaces")))
        except (RuntimeError, OSError) as error:
            check.note("the admin signs in to the console at its new name", False, error)
        s, fresh = recover.end_user(state, "/auth/v1/token?grant_type=refresh_token",
                                    {"refresh_token": (session or {}).get("refresh_token")})
        check.note("an end user who signed in before goes on at the new name", s == 200, s)
        token = fresh.get("access_token") if isinstance(fresh, dict) else None
        at_new = recover.end_user(state, "/auth/v1/user", bearer=token)[0]
    with before.called():
        at_old = recover.end_user(state, "/auth/v1/user", bearer=token)[0]
    check.note("and an app that still calls the API's name before gets its user too", (at_new, at_old) == (200, 200),
               f"{at_new} {at_old}")

    pages = {
        "the console": (before.console + "/account/security?a=b", now.console + "/account/security?a=b"),
        "an app": (before.app + "/plain?a=b", now.app + "/plain?a=b"),
        "the sign-in pages": (before.signin + "/", now.signin + "/"),
    }
    for what, (old, new) in pages.items():
        status, leads, _ = ask(old, PAGE)
        check.note(f"a page of {what} opened at the name before leads to the new one", (status, leads) == (307, new),
                   f"{status} {leads}")
    called = ask(before.app + "/")[0], ask(f"{before.console}/v1/projects/{state['project']}",
                                           {"Authorization": f"Bearer {state['token']}"})[0]
    check.note("programs are answered at the names before: an app, the console's API with a token",
               called == (200, 200), called)
    status, _, said = ask(now.app + "/named")
    given = json.loads(said) if status == 200 else {}
    check.note("the app has its new addresses", given.get("OXARIUM_URL") == now.app and
               (given.get("OXARIUM_AUTH_ISSUER") or "").startswith(now.signin), f"{status} {said[:300]}")
    check.note("an app from the server's own registry runs under its new name", says(now.pushed, salt),
               ask(now.pushed + "/"))
    listed = drive.on_machine("oxarium-install", "status")
    check.note("`oxarium-install status` names both", f"console: {now.console}" in listed and
               f"was at:  {before.host}," in listed, listed[:600])


def back(check, state, domain):
    before, now = Names(state, domain), Names(state, os.environ["DOMAIN"], os.environ["CONSOLE"])
    words = [now.host] if now.host[-1].isdigit() else [now.domain, "--console-host", now.host]
    with before.called():
        _, session = recover.end_user_sign_in(state)
    since = time.time()
    code, said = domain_command(*words, "--yes")
    check.note("back to the names before, without a question", code == 0, f"exit {code}: {said[-400:]}", time.time() - since)
    if code != 0:
        return
    restarted(state)
    check.note("the apps have started again after the way back", True, seconds=time.time() - since)
    at_the_new_names(check, state, before, now, session, "two")
    check.note("the names it has again lead nowhere else", ask(now.app + "/", PAGE)[0] == 200, ask(now.app + "/", PAGE)[:2])


def main():
    a = sys.argv[1:]
    if len(a) == 4 and a[0] == "names":
        names = Names(json.load(open(a[1])), a[2], a[3])
        print(" ".join(url.split("//")[1] for url in (names.console, names.app, names.api, names.signin)))
        return
    if len(a) < 3 or (a[0], len(a)) not in (("refused", 3), ("there", 5), ("back", 4)):
        sys.exit(__doc__)
    check, state = Check(a[2]), json.load(open(a[1]))
    if a[0] == "refused":
        refused(check, state)
    elif a[0] == "there":
        there(check, state, a[3], a[4])
    else:
        back(check, state, a[3])


if __name__ == "__main__":
    main()
