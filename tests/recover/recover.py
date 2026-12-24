"""The recover gate's side on the runner (tests/recover/README.md).

  recover.py site STATE.json            on the first machine: the admin with a second factor, a project with a
                                        secret variable, a database with rows, the app; prints the app's names
  recover.py site-rest STATE.json       once those names reach the machine: an end user with a password, an
                                        unused refresh token and a console session kept, the app's answer
  recover.py backup STATE.json SINCE    a backup of the project's database in the bucket, finished after SINCE
  recover.py view STATE.json OUT.json   what the console says of the project (for "nothing else changed")
  recover.py probe STATE.json OUT.json STOP
                                        until the file STOP exists: the console, a signed-in console session,
                                        end-user sign-ins, admin sign-ins and the app, each as often as it may
  recover.py first STATE.json START OUT.json
                                        from START (epoch seconds): the app's first answer, and its first
                                        answer with all its rows and its secret
  recover.py restored STATE.json OUT.json
                                        on the second machine: rows, the end user and the old refresh token,
                                        the admin, the old console session refused, the app's secret

env: DOMAIN, ADMIN_EMAIL, ADMIN_PASSWORD_FILE, CA, APP_IMAGE (site), SSH_KEY, MAIL_DIR, SSH_PORT (2222),
     CA_FROM_MACHINE (first: fetch the CA from the machine over ssh once it has one)
Secrets (the end user's password, the tokens, the session) stay in STATE.json (0600) and are never printed.
"""

import datetime
import hashlib
import importlib.util
import json
import os
import secrets
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("drive", os.path.join(HERE, "..", "one-server", "drive.py"))
drive = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(drive)

DOMAIN = drive.DOMAIN
CONSOLE = drive.CONSOLE
END_USER = f"kept-user@{DOMAIN}"


def save(path, state):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(state, f)


def admin_password():
    return open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip()


def request(url, body=None, headers=None, method=None, context=None, timeout=10):
    """(status, parsed body or text); a connection that fails is status 0."""
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method or ("POST" if data is not None else "GET"))
    req.add_header("User-Agent", drive.BROWSER)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=context or drive.tls()) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as error:
        status, raw = error.code, error.read()
    except (OSError, ssl.SSLError):
        return 0, None
    try:
        return status, json.loads(raw) if raw else None
    except ValueError:
        return status, raw[:500].decode("utf-8", "replace")


def end_user(state, path, body=None, bearer=None, method=None, context=None):
    headers = {"apikey": state["ref"]}
    if bearer:
        headers["Authorization"] = f"Bearer {bearer}"
    return request(state["api_host"] + path, body, headers, method, context)


def items(answer):
    if isinstance(answer, dict) and "data" in answer:
        answer = answer["data"]
    return answer if isinstance(answer, list) else []


# ---------------------------------------------------------------- site


def site(path):
    email, password = os.environ["ADMIN_EMAIL"], admin_password()
    owner = drive.sign_in(email, password)
    secret = owner.call("POST", "/v1/me/mfa/totp")["secret"]
    owner.call("POST", "/v1/me/mfa/totp/enable", {"code": drive.totp(secret)})
    owner = drive.sign_in(email, password, secret)
    workspace = owner.call("GET", "/v1/me")["workspaces"][0]["id"]

    project = owner.call("POST", f"/v1/workspaces/{workspace}/projects", {"name": "Kept"})
    envs = owner.call("GET", f"/v1/projects/{project['id']}/environments")["data"]
    env = next(e for e in envs if e["kind"] == "production")
    word = secrets.token_urlsafe(24)
    owner.call("PUT", f"/v1/environments/{env['id']}/variables/SECRET_WORD", {"value": word})
    owner.call("POST", f"/v1/environments/{env['id']}/database")
    database = drive.wait(
        "database",
        lambda: (lambda d: d if d["status"] == "ready" else None)(
            owner.call("GET", f"/v1/environments/{env['id']}/database")
        ),
    )
    migration = open(os.path.join(HERE, "app", "0001_notes.sql")).read()
    deployment = owner.call(
        "POST",
        f"/v1/environments/{env['id']}/deployments",
        {
            "source": {
                "type": "images",
                "images": {"web": os.environ["APP_IMAGE"]},
                "config": '[services.web]\nkind = "web"\nport = 8080\n',
                "migrations": [{"name": "0001_notes.sql", "sql": migration}],
            }
        },
    )

    def live():
        d = owner.call("GET", f"/v1/deployments/{deployment['id']}")
        if d["status"] in ("failed", "canceled", "superseded"):
            raise RuntimeError(f"deployment {d['status']}: {d.get('status_message')} {d.get('status_detail')}")
        return d if d["status"] == "ready" else None

    drive.wait("deployment", live, seconds=900)
    owner.call(
        "PUT",
        f"/v1/workspaces/{workspace}/auth",
        {"enabled": True, "signup": "open", "methods": {"email_code": False, "password": True}},
    )
    drive.wait("sign-in", lambda: owner.call("GET", f"/v1/workspaces/{workspace}/auth")["state"] == "ready", 600)

    state = {
        "workspace": workspace,
        "project": project["id"],
        "ref": project["ref"],
        "environment": env["id"],
        "database": database["id"],
        "app": f"https://web-{project['ref']}.apps.{DOMAIN}",
        "api_host": f"https://{project['ref']}.apps.{DOMAIN}",
        "totp_secret": secret,
        "secret_sha256": hashlib.sha256(word.encode()).hexdigest(),
        "end_user_password": secrets.token_urlsafe(24),
    }
    save(path, state)
    # The names of the app are known now: the shell points them at the machine before site-rest.
    print(f"{state['app'].split('//')[1]} {state['api_host'].split('//')[1]}")


def site_rest(path):
    """The end user, the kept session and the app's expected answer, once the names reach the machine."""
    state = json.load(open(path))
    asked = drive.mailed_since()
    status, up = end_user(state, "/auth/v1/signup", {"email": END_USER, "password": state["end_user_password"]})
    if status != 200:
        raise RuntimeError(f"sign-up: {status} {up}")
    if not (up or {}).get("access_token"):
        code = drive.wait("sign-up code", lambda: drive.newest_code(END_USER, asked), seconds=60, every=1)
        status, _ = end_user(state, "/auth/v1/verify", {"email": END_USER, "token": code, "type": "signup"})
        if status != 200:
            raise RuntimeError(f"verify: {status}")
    status, session = end_user(
        state, "/auth/v1/token?grant_type=password", {"email": END_USER, "password": state["end_user_password"]}
    )
    if status != 200:
        raise RuntimeError(f"end-user sign-in: {status}")
    # Never used before the restore: a refresh token rotates, and one used twice ends its session.
    state["kept_refresh_token"] = session["refresh_token"]

    console = drive.sign_in(os.environ["ADMIN_EMAIL"], admin_password(), state["totp_secret"])
    sid = next((c.value for c in console.jar if c.name == "__Host-sid"), None)
    if not sid:
        raise RuntimeError("the console session has no __Host-sid cookie")
    state["console_cookie"] = sid
    status, _ = request(CONSOLE + "/v1/me", headers={"Cookie": f"__Host-sid={sid}"})
    if status != 200:
        raise RuntimeError(f"the kept console session: {status}")

    def answers():
        s, body = request(state["app"] + "/")
        return body if s == 200 and isinstance(body, dict) and body.get("rows") == 5000 else None

    body = drive.wait("the app with its rows", answers, seconds=300, every=3)
    if body["secret_sha256"] != state["secret_sha256"]:
        raise RuntimeError("the app does not have its secret variable")
    state["checksum"] = body["checksum"]
    state["rows"] = body["rows"]
    save(path, state)
    print(json.dumps({"site": "ready", "rows": body["rows"], "checksum": body["checksum"]}))


def backup(path, since):
    state = json.load(open(path))
    owner = drive.sign_in(os.environ["ADMIN_EMAIL"], admin_password(), state["totp_secret"])
    url = f"/v1/databases/{state['database']}/backups"
    start = time.time()
    drive.wait("backup asked", lambda: owner.call("POST", url, {}, expect=(202, 204, 409)) is None, 300, 5)

    def listed():
        for b in owner.call("GET", url)["data"]:
            done = b.get("finished_at")
            if done and datetime.datetime.fromisoformat(done.replace("Z", "+00:00")).timestamp() > since:
                return b
        return None

    b = drive.wait("backup listed", listed, seconds=600, every=5)
    print(json.dumps({"database_backup": b["name"], "seconds": round(time.time() - start)}))


def view(path, out):
    """Ids, names and states of what the project has: the same before and after the upgrade."""
    state = json.load(open(path))
    owner = drive.sign_in(os.environ["ADMIN_EMAIL"], admin_password(), state["totp_secret"])
    project = owner.call("GET", f"/v1/projects/{state['project']}")
    database = owner.call("GET", f"/v1/environments/{state['environment']}/database")
    services = owner.call("GET", f"/v1/environments/{state['environment']}/services")
    variables = owner.call("GET", f"/v1/environments/{state['environment']}/variables")
    auth = owner.call("GET", f"/v1/workspaces/{state['workspace']}/auth")
    result = {
        "project": {k: project.get(k) for k in ("id", "name", "ref")},
        "database": {k: database.get(k) for k in ("id", "status", "tier")},
        "services": sorted(s.get("name", "") for s in items(services)),
        "variables": sorted(v.get("key", "") for v in items(variables)),
        "auth": {k: auth.get(k) for k in ("enabled", "signup", "methods", "state")},
    }
    save(out, result)
    print(json.dumps(result))


# ---------------------------------------------------------------- probe


def probe(path, out, stop):
    state = json.load(open(path))
    password = admin_password()
    session = drive.sign_in(os.environ["ADMIN_EMAIL"], password, state["totp_secret"])
    sid = next(c.value for c in session.jar if c.name == "__Host-sid")
    log, lock = {}, threading.Lock()
    open(out + ".started", "w").close()

    def record(kind, start, ok, said):
        with lock:
            log.setdefault(kind, []).append((start, ok, said, round(time.time() - start, 2)))

    def loop(kind, every, check):
        while not os.path.exists(stop):
            start = time.time()
            try:
                # A check answers its HTTP status (0: no connection), or True/False.
                said = check()
            except Exception as error:  # noqa: BLE001 - a failure is what is counted
                said = type(error).__name__
            ok = said is True or said == 200
            record(kind, start, ok, said)
            time.sleep(max(0.0, every - (time.time() - start)))

    def admin_sign_in():
        # One per TOTP step: a code used twice is refused as a replay.
        time.sleep(30 - time.time() % 30 + 1)
        s, r = request(CONSOLE + "/v1/auth/login", {"email": os.environ["ADMIN_EMAIL"], "password": password},
                       headers={"Origin": CONSOLE})
        if s != 200 or not isinstance(r, dict):
            return False
        if r.get("status") != "mfa_required":
            return r.get("status") == "ok"
        s, _ = request(CONSOLE + "/v1/auth/login/mfa",
                       {"mfa_ticket": r["mfa_ticket"], "code": drive.totp(state["totp_secret"])},
                       headers={"Origin": CONSOLE})
        return s == 200

    checks = [
        ("console", 0.2, lambda: request(CONSOLE + "/healthz", timeout=3)[0]),
        ("console session", 0.5, lambda: request(CONSOLE + "/v1/me", headers={"Cookie": f"__Host-sid={sid}"},
                                                 timeout=5)[0]),
        ("end-user sign-in", 1.0, lambda: end_user(state, "/auth/v1/token?grant_type=password",
                                                   {"email": END_USER, "password": state["end_user_password"]})[0]),
        ("admin sign-in", 0.0, admin_sign_in),
        ("app", 0.5, lambda: request(state["app"] + "/", timeout=5)[0]),
    ]
    threads = [threading.Thread(target=loop, args=c, daemon=True) for c in checks]
    for t in threads:
        t.start()
    while not os.path.exists(stop):
        time.sleep(0.5)
    for t in threads:
        t.join(timeout=40)
    with lock:
        result = {kind: outages(samples) for kind, samples in log.items()}
    save(out, result)
    print(json.dumps(result))


def outages(samples):
    """How many tries, how many failed, and the longest time without an answer (from the last good try
    before a failure to the first good one after it); each failure with its time (from the first try),
    what it said (HTTP status, 0 for no connection, or the exception) and how long it took."""
    samples.sort()
    failed = sum(1 for s in samples if not s[1])
    first = samples[0][0] if samples else 0.0
    failures = [[round(s[0] - first, 2), s[2], s[3]] for s in samples if not s[1]][:50]
    longest, last_ok, down_since = 0.0, None, None
    for t, ok, *_ in samples:
        if ok:
            if down_since is not None:
                longest = max(longest, t - (last_ok if last_ok is not None else down_since))
                down_since = None
            last_ok = t
        elif down_since is None:
            down_since = t
    open_end = down_since is not None
    if open_end:
        longest = max(longest, samples[-1][0] - (last_ok if last_ok is not None else down_since))
    return {"tries": len(samples), "failed": failed, "longest_s": round(longest, 1), "down_at_the_end": open_end,
            "failures": failures}


# ---------------------------------------------------------------- the second machine


def machine_ca():
    """The CA of the machine's self-signed certificate, once the restore has made one."""
    ca = os.environ["CA"]
    if os.path.exists(ca) and os.path.getsize(ca) > 0:
        return True
    if not os.environ.get("CA_FROM_MACHINE"):
        return False
    got = subprocess.run(
        ["ssh", "-i", os.environ["SSH_KEY"], "-p", os.environ.get("SSH_PORT", "2222"), "-o",
         "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR",
         "-o", "ConnectTimeout=5", "debian@127.0.0.1", "sudo cat /etc/oxarium/tls/ca.pem 2>/dev/null"],
        capture_output=True, text=True, timeout=30,
    ).stdout
    if "BEGIN CERTIFICATE" not in got:
        return False
    with open(ca, "w") as f:
        f.write(got)
    return True


def first(path, start, out):
    state = json.load(open(path))
    start = float(start)
    result = {"app_first_answer_s": None, "app_whole_s": None}
    deadline = time.time() + 2400
    while time.time() < deadline:
        if machine_ca():
            s, body = request(state["app"] + "/", timeout=5)
            now = round(time.time() - start, 1)
            if s in (200, 503) and result["app_first_answer_s"] is None and body is not None:
                # 503 with the app's own reason: the app runs, its database is not back yet.
                result["app_first_answer_s"] = now
            if s == 200 and isinstance(body, dict) and body.get("checksum") == state["checksum"] and \
                    body.get("secret_sha256") == state["secret_sha256"]:
                result["app_whole_s"] = now
                break
        time.sleep(1)
    save(out, result)
    print(json.dumps(result))
    sys.exit(0 if result["app_whole_s"] is not None else 1)


def restored(path, out):
    state = json.load(open(path))
    checks = []

    def check(name, ok, detail=""):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    s, body = request(state["app"] + "/")
    good = s == 200 and isinstance(body, dict)
    check("rows: count and checksum", good and body.get("rows") == state["rows"] and
          body.get("checksum") == state["checksum"], f"{s} {body.get('rows') if good else ''}")
    check("the app's secret variable", good and body.get("secret_sha256") == state["secret_sha256"])

    s, _ = end_user(state, "/auth/v1/token?grant_type=password",
                    {"email": END_USER, "password": state["end_user_password"]})
    check("the end user signs in", s == 200, str(s))
    s, fresh = end_user(state, "/auth/v1/token?grant_type=refresh_token",
                        {"refresh_token": state["kept_refresh_token"]})
    check("the end user's old session refreshes", s == 200 and bool((fresh or {}).get("access_token")), str(s))

    try:
        drive.sign_in(os.environ["ADMIN_EMAIL"], admin_password(), state["totp_secret"]).call("GET", "/v1/me")
        check("the console admin signs in", True)
    except RuntimeError as error:
        check("the console admin signs in", False, str(error)[:200])
    s, _ = request(CONSOLE + "/v1/me", headers={"Cookie": f"__Host-sid={state['console_cookie']}"})
    check("the old console session is refused", s == 401, str(s))

    save(out, {"checks": checks})
    for c in checks:
        print(f"{'ok' if c['ok'] else 'FAIL'}: {c['check']} {c['detail']}".rstrip())
    sys.exit(0 if all(c["ok"] for c in checks) else 1)


def main():
    a = sys.argv[1:]
    if a[:1] == ["site"] and len(a) == 2:
        site(a[1])
    elif a[:1] == ["site-rest"] and len(a) == 2:
        site_rest(a[1])
    elif a[:1] == ["backup"] and len(a) == 3:
        backup(a[1], float(a[2]))
    elif a[:1] == ["view"] and len(a) == 3:
        view(a[1], a[2])
    elif a[:1] == ["probe"] and len(a) == 4:
        probe(a[1], a[2], a[3])
    elif a[:1] == ["first"] and len(a) == 4:
        first(a[1], a[2], a[3])
    elif a[:1] == ["restored"] and len(a) == 3:
        restored(a[1], a[2])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
