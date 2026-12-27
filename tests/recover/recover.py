"""The recover gate's side on the runner (tests/recover/README.md).

  recover.py site STATE.json            on the first machine: the admin with a second factor, a project with a
                                        secret variable, a database with rows, the app; prints the app's names
  recover.py names STATE.json           the app's names below DOMAIN (a restored server may have another one)
  recover.py site-rest STATE.json       once those names reach the machine: an end user with a password, an
                                        unused refresh token and a console session kept, the app's answer
  recover.py data-api STATE.json        the Data API switched on, a table that anybody may use, a row written and
                                        read over it with the project's public key
  recover.py data-api-row STATE.json    that row over the Data API once more, within three minutes
  recover.py issuer STATE.json          the app has its project's issuer: at once, or it is shown as behind and has
                                        it after a restart
  recover.py backup STATE.json SINCE    backups of the project's and the workspace's database in the bucket,
                                        finished after SINCE
  recover.py bucket STATE.json DAYS     on a server that keeps its backups itself: the console says so, and that
                                        they go back DAYS; then the run's bucket is stored (bucket.env, bucket.secret),
                                        and both databases begin there without being asked
  recover.py view STATE.json OUT.json   what the console says of the project (for "nothing else changed")
  recover.py probe STATE.json OUT.json STOP
                                        until the file STOP exists: the console, a signed-in console session,
                                        end-user sign-ins, admin sign-ins and the app, each as often as it may,
                                        and a signed-in end user's requests, one after another without a pause
  recover.py first STATE.json START OUT.json
                                        from START (epoch seconds): the app's first answer, its first answer
                                        with all its rows and its secret, an end user's first sign-in
  recover.py restored STATE.json OUT.json
                                        on the second machine: rows, the end user and the old refresh token,
                                        the admin, the old console session refused, the app's secret, the row
                                        over the Data API; keeps the new token and session for the next restore

env: DOMAIN, CONSOLE (drive.py), ADMIN_EMAIL, ADMIN_PASSWORD_FILE, CA, APP_IMAGE (site), SSH_KEY, MAIL_DIR,
SSH_PORT (2222)
Secrets (the end user's password, the tokens, the session) stay in STATE.json (0600) and are never printed.
"""

import datetime
import hashlib
import importlib.util
import json
import os
import secrets
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("drive", os.path.join(HERE, "..", "one-server", "drive.py"))
drive = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(drive)

CONSOLE = drive.CONSOLE
END_USER = "kept-user@one-server.test"


def app(state):
    return f"https://web-{state['ref']}.apps.{drive.DOMAIN}"


def api(state):
    return f"https://{state['ref']}.apps.{drive.DOMAIN}"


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
    return request(api(state) + path, body, headers, method, context)


def end_user_sign_in(state):
    return end_user(state, "/auth/v1/token?grant_type=password",
                    {"email": END_USER, "password": state["end_user_password"]})


def console_session(state):
    """The cookie of a new session of the admin's."""
    session = drive.sign_in(os.environ["ADMIN_EMAIL"], admin_password(), state["totp_secret"])
    sid = next((c.value for c in session.jar if c.name == "__Host-sid"), None)
    if not sid:
        raise RuntimeError("the console session has no __Host-sid cookie")
    return sid


def me(sid, timeout=10):
    return request(CONSOLE + "/v1/me", headers={"Cookie": f"__Host-sid={sid}"}, timeout=timeout)[0]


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
    # Before the deployment: the app gets its project's issuer among its variables.
    owner.call(
        "PUT",
        f"/v1/workspaces/{workspace}/auth",
        {"enabled": True, "signup": "open", "methods": {"email_code": False, "password": True}},
    )
    drive.wait("sign-in", lambda: owner.call("GET", f"/v1/workspaces/{workspace}/auth")["state"] == "ready", 600)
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

    state = {
        "workspace": workspace,
        "project": project["id"],
        "ref": project["ref"],
        "environment": env["id"],
        "database": database["id"],
        "totp_secret": secret,
        "secret_sha256": hashlib.sha256(word.encode()).hexdigest(),
        "end_user_password": secrets.token_urlsafe(24),
    }
    save(path, state)
    # The names of the app are known now: the shell points them at the machine before site-rest.
    names(path)


def names(path):
    state = json.load(open(path))
    print(" ".join(url.split("//")[1] for url in (app(state), api(state))))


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
    status, session = end_user_sign_in(state)
    if status != 200:
        raise RuntimeError(f"end-user sign-in: {status}")
    # Never used before the restore: a refresh token rotates, and one used twice ends its session.
    state["kept_refresh_token"] = session["refresh_token"]

    state["console_cookie"] = console_session(state)
    status = me(state["console_cookie"])
    if status != 200:
        raise RuntimeError(f"the kept console session: {status}")

    def answers():
        s, body = request(app(state) + "/")
        return body if s == 200 and isinstance(body, dict) and body.get("rows") == 5000 else None

    body = drive.wait("the app with its rows", answers, seconds=300, every=3)
    if body["secret_sha256"] != state["secret_sha256"]:
        raise RuntimeError("the app does not have its secret variable")
    state["checksum"] = body["checksum"]
    state["rows"] = body["rows"]
    save(path, state)
    print(json.dumps({"site": "ready", "rows": body["rows"], "checksum": body["checksum"]}))


# Made while the API is on, so the table has row level security from its first moment; the policy opens it.
KEPT = (
    "CREATE TABLE kept (id int PRIMARY KEY, body text NOT NULL)",
    "CREATE POLICY anybody ON kept TO anon USING (true) WITH CHECK (true)",
)


def kept_row(state, body=None):
    """The answer of the Data API: the row written (with `body`) or read, with the public key alone."""
    path = "/rest/v1/kept" + ("" if body else "?select=body&id=eq.1")
    return request(api(state) + path, body, {"apikey": state["ref"]})


def kept_row_again(state):
    """Whether the Data API answers with the row written before, and what it said last, after how long."""
    start, wanted = time.time(), (200, [{"body": state["kept_row"]}])
    while (last := kept_row(state)) != wanted and time.time() < start + 180:
        time.sleep(2)
    said = "" if last == wanted else f" {json.dumps(last[1])[:300]}"
    return last == wanted, f"{last[0]} after {round(time.time() - start, 1)} s{said}"


def data_api_row(path):
    right, said = kept_row_again(json.load(open(path)))
    print(f"the row over the Data API: {said}")
    sys.exit(0 if right else 1)


def data_api(path):
    state = json.load(open(path))
    owner = drive.sign_in(os.environ["ADMIN_EMAIL"], admin_password(), state["totp_secret"])
    switched = drive.data_api_on(owner, state)
    for sql in KEPT:
        owner.call("POST", f"/v1/databases/{state['database']}/query", {"sql": sql, "read_only": False})
    word = secrets.token_urlsafe(24)
    answers = []

    def written():
        # Not asked again blindly: a row that is there already is this one, whose answer was lost.
        answers.append(kept_row(state, {"id": 1, "body": word})[0])
        return answers[-1] in (201, 409)

    drive.wait("a row written over the Data API", written, seconds=60, every=1)
    read = kept_row(state)
    if read != (200, [{"body": word}]):
        raise RuntimeError(f"the row over the Data API: {read[0]}")
    state["kept_row"] = word
    save(path, state)
    print(json.dumps({"data_api": "on", "switched_s": switched, "answers": answers}))


def issuer(path):
    """An app that started before 0.2.0 was told the address of the sign-in pages: that stays until it starts again."""
    state = json.load(open(path))
    owner = drive.sign_in(os.environ["ADMIN_EMAIL"], admin_password(), state["totp_secret"])
    environment, right = f"/v1/environments/{state['environment']}", f"{api(state)}/auth/v1"

    def told():
        status, body = request(app(state) + "/")
        return body["issuer"] if status == 200 else None

    before, start = drive.wait("the app", told, 60, 2), time.time()
    if before != right:
        behind = lambda: all(s["config_stale"] for s in owner.call("GET", environment + "/services")["data"])  # noqa: E731
        drive.wait("the app shown as behind", behind, 60, 2)
        owner.call("POST", environment + "/restart", {})
        drive.wait("its project's issuer in the app", lambda: told() == right, 300, 2)
    print(json.dumps({"issuer": "at once" if before == right else "after a restart", "seconds": round(time.time() - start, 1)}))


def backup(path, since, ask=True):
    state = json.load(open(path))
    owner = drive.sign_in(os.environ["ADMIN_EMAIL"], admin_password(), state["totp_secret"])
    workspace = owner.call("GET", f"/v1/workspaces/{state['workspace']}/database")["id"]
    start = time.time()
    done = {}
    for kind, database in (("project", state["database"]), ("workspace", workspace)):
        url = f"/v1/databases/{database}/backups"
        if ask:
            drive.wait("backup asked", lambda: owner.call("POST", url, {}, expect=(202, 204, 409)) is None, 300, 5)

        def listed():
            for b in owner.call("GET", url)["data"]:
                end = b.get("finished_at")
                if end and datetime.datetime.fromisoformat(end.replace("Z", "+00:00")).timestamp() > since:
                    return b
            return None

        done[kind] = drive.wait(f"backup of the {kind}'s database", listed, seconds=600, every=5)["name"]
    print(json.dumps({"database_backups": done, "seconds": round(time.time() - start)}))


def bucket(path, days):
    state = json.load(open(path))
    owner = drive.sign_in(os.environ["ADMIN_EMAIL"], admin_password(), state["totp_secret"])
    url = "/v1/instance/settings/storage"
    said = owner.call("GET", url)
    if (said["source"], said["values"].get("pitr_days")) != ("server", days):
        sys.exit(f"the storage's settings say {said['source']} and {said['values'].get('pitr_days')} days")
    stored = {field: os.environ[f"OXARIUM_S3_{field.upper()}"] for field in ("endpoint", "region", "bucket", "access_key_id")}
    stored |= {"force_path_style": True, "secret_access_key": open("bucket.secret").read().strip()}
    asked = time.time()
    owner.call("PUT", url, stored)

    def applied():   # the control plane starts again with it
        try:
            now = owner.call("GET", url)
        except (OSError, RuntimeError):
            return False
        return now["source"] == "api" and now["applied"]

    drive.wait("the bucket in use", applied, 120, 2)
    backup(path, asked, ask=False)


# What an app is told of its environment since 0.1.0-rc.4: one from before gets them once, as the release starts.
ADDRESSES = ("OXARIUM_API_URL", "OXARIUM_PUBLISHABLE_KEY", "OXARIUM_SIGN_IN_URL")


def view(path, out):
    """Ids, names and states of what the project has: the same before and after the upgrade, but `addresses`."""
    state = json.load(open(path))
    owner = drive.sign_in(os.environ["ADMIN_EMAIL"], admin_password(), state["totp_secret"])
    project = owner.call("GET", f"/v1/projects/{state['project']}")
    database = owner.call("GET", f"/v1/environments/{state['environment']}/database")
    services = owner.call("GET", f"/v1/environments/{state['environment']}/services")
    variables = owner.call("GET", f"/v1/environments/{state['environment']}/variables")
    auth = owner.call("GET", f"/v1/workspaces/{state['workspace']}/auth")
    keys = sorted(v.get("key", "") for v in items(variables))
    result = {
        "project": {k: project.get(k) for k in ("id", "name", "ref")},
        "database": {k: database.get(k) for k in ("id", "status", "tier")},
        "services": sorted(s.get("name", "") for s in items(services)),
        "variables": [key for key in keys if key not in ADDRESSES],
        "addresses": [key for key in keys if key in ADDRESSES],
        # The methods that are on: a release may bring a new one, and that is off until somebody wants it.
        "auth": {**{k: auth.get(k) for k in ("enabled", "signup", "state")}, "methods": sorted(k for k, on in auth["methods"].items() if on)},
    }
    save(out, result)
    print(json.dumps(result))


# ---------------------------------------------------------------- probe


def probe(path, out, stop):
    state = json.load(open(path))
    password = admin_password()
    sid = console_session(state)
    status, session = end_user_sign_in(state)
    if status != 200:
        raise RuntimeError(f"end-user sign-in before the upgrade: {status}")
    token = session["access_token"]   # good for ten minutes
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
        page = {"Origin": CONSOLE, "Sec-Fetch-Site": "same-origin"}   # what a browser says of a request by the console's page
        s, r = request(CONSOLE + "/v1/auth/login", {"email": os.environ["ADMIN_EMAIL"], "password": password}, headers=page)
        if s != 200 or not isinstance(r, dict):
            return False
        if r.get("status") != "mfa_required":
            return r.get("status") == "ok"
        s, _ = request(CONSOLE + "/v1/auth/login/mfa",
                       {"mfa_ticket": r["mfa_ticket"], "code": drive.totp(state["totp_secret"])}, headers=page)
        return s == 200

    checks = [
        ("console", 0.2, lambda: request(CONSOLE + "/healthz", timeout=3)[0]),
        ("console session", 0.5, lambda: me(sid, timeout=5)),
        ("end-user sign-in", 1.0, lambda: end_user_sign_in(state)[0]),
        # Always one under way: also at the moment when a part of the server is replaced.
        ("end user's session", 0.0, lambda: end_user(state, "/auth/v1/user", bearer=token)[0]),
        ("admin sign-in", 0.0, admin_sign_in),
        ("app", 0.5, lambda: request(app(state) + "/", timeout=5)[0]),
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


def utc(moment):
    return datetime.datetime.fromtimestamp(moment, datetime.timezone.utc).strftime("%H:%M:%S.%f")[:-3]


def outages(samples):
    """How many tries, how many failed, and the longest time without an answer (from the last good try
    before a failure to the first good one after it); each failure with its time (from the first try),
    what it said (HTTP status, 0 for no connection, or the exception), how long it took, and when that
    was (UTC, for the server's log)."""
    samples.sort()
    failed = sum(1 for s in samples if not s[1])
    first = samples[0][0] if samples else 0.0
    failures = [[round(s[0] - first, 2), s[2], s[3], utc(s[0])] for s in samples if not s[1]][:50]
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


def first(path, start, out):
    state = json.load(open(path))
    start = float(start)

    def plain():
        # /plain needs no database: only the app itself says this (the router has a 503 of its own).
        return request(app(state) + "/plain", timeout=5) == (200, {"plain": True})

    def whole():
        s, body = request(app(state) + "/", timeout=5)
        return s == 200 and isinstance(body, dict) and body.get("checksum") == state["checksum"] and \
            body.get("secret_sha256") == state["secret_sha256"]

    checks = {"app_first_answer_s": plain, "app_whole_s": whole, "signin_s": lambda: end_user_sign_in(state)[0] == 200}
    result = dict.fromkeys(checks)
    deadline = time.time() + 900
    while None in result.values() and time.time() < deadline:
        for what, check in checks.items():
            if result[what] is None and check():
                result[what] = round(time.time() - start, 1)
        time.sleep(1)
    save(out, result)
    print(json.dumps(result))
    sys.exit(1 if None in result.values() else 0)


def restored(path, out):
    state = json.load(open(path))
    checks = []

    def check(name, ok, detail=""):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    s, body = request(app(state) + "/")
    good = s == 200 and isinstance(body, dict)
    check("rows: count and checksum", good and body.get("rows") == state["rows"] and
          body.get("checksum") == state["checksum"], f"{s} {body.get('rows') if good else ''}")
    check("the app's secret variable", good and body.get("secret_sha256") == state["secret_sha256"])

    s, _ = end_user_sign_in(state)
    check("the end user signs in", s == 200, str(s))
    s, fresh = end_user(state, "/auth/v1/token?grant_type=refresh_token",
                        {"refresh_token": state["kept_refresh_token"]})
    refreshed = s == 200 and isinstance(fresh, dict) and bool(fresh.get("access_token"))
    check("the end user's old session refreshes", refreshed, str(s))

    s = me(state["console_cookie"])
    check("the old console session is refused", s == 401, str(s))
    try:
        sid = console_session(state)
        check("the console admin signs in", me(sid) == 200)
        state["console_cookie"] = sid
        s, auth = request(f"{CONSOLE}/v1/projects/{state['project']}/auth", headers={"Cookie": f"__Host-sid={sid}"})
        issuer = auth["oidc"]["issuer"] if s == 200 else ""
        given = body.get("issuer") if good else None
        check("the app has its project's issuer under the server's names",
              given == issuer == f"{api(state)}/auth/v1", f"{given}, the console says {issuer}")
    except RuntimeError as error:
        check("the console admin signs in", False, str(error)[:200])

    if "kept_row" in state:
        check("the Data API answers with its row", *kept_row_again(state))

    if refreshed:
        state["kept_refresh_token"] = fresh["refresh_token"]
    save(path, state)
    save(out, {"checks": checks})
    for c in checks:
        print(f"{'ok' if c['ok'] else 'FAIL'}: {c['check']} {c['detail']}".rstrip())
    sys.exit(0 if all(c["ok"] for c in checks) else 1)


def main():
    a = sys.argv[1:]
    if a[:1] == ["site"] and len(a) == 2:
        site(a[1])
    elif a[:1] == ["names"] and len(a) == 2:
        names(a[1])
    elif a[:1] == ["site-rest"] and len(a) == 2:
        site_rest(a[1])
    elif a[:1] == ["data-api"] and len(a) == 2:
        data_api(a[1])
    elif a[:1] == ["data-api-row"] and len(a) == 2:
        data_api_row(a[1])
    elif a[:1] == ["issuer"] and len(a) == 2:
        issuer(a[1])
    elif a[:1] == ["backup"] and len(a) == 3:
        backup(a[1], float(a[2]))
    elif a[:1] == ["bucket"] and len(a) == 3:
        bucket(a[1], int(a[2]))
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
