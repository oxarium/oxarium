#!/usr/bin/env python3
"""Signs in to an app the way a person does, and looks whether anything opens without it.

    python3 -I signin-c.py <slug> <address> <user> <password> [--again]

It leaves a little test data in the app; with --again it looks for that data (after a restart or an update).
Exit 0: all right. For an app that has a password only, give "" as the user. INSECURE=1 skips the check of the certificate.

From the line "what these apps need besides" on, it can go into the gate's file as it is: it uses BASE, FORM, again, ask, status,
wait, check, closed, form and bearer from there, and the modules hashlib, json, re, time and urllib.parse.
"""
import base64, hashlib, http.client, json, os, re, ssl, sys, time, urllib.parse

again, bad = False, []
FORM = {"Content-Type": "application/x-www-form-urlencoded"}


def connect(timeout=60):
    u = urllib.parse.urlsplit(BASE)
    if u.scheme == "http":
        return http.client.HTTPConnection(u.hostname, u.port or 80, timeout=timeout)
    trust = ssl._create_unverified_context() if os.environ.get("INSECURE") else None
    return http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=timeout, context=trust)


def ask(method, path, body=None, headers=None, auth=None, timeout=60, raw=False):
    h = dict(headers or {})
    if auth:
        h["Authorization"] = "Basic " + base64.b64encode(":".join(auth).encode()).decode()
    if isinstance(body, (dict, list)):
        body = json.dumps(body)
        h.setdefault("Content-Type", "application/json")
    c = connect(timeout)
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    text = r.read().decode("utf-8", "replace")
    print(" ", method, path[:80], "->", r.status, flush=True)
    return (r.status, text, r) if raw else (r.status, text)


def status(method, path, **how):
    return ask(method, path, **how)[0]


def wait(path="/", seconds=300, ok=lambda s: s < 500):
    end = time.time() + seconds
    while True:
        try:
            s, b = ask("GET", path)
            if ok(s):
                return b
        except OSError as e:
            print("  waits:", e, flush=True)
        if time.time() > end:
            sys.exit(f"BAD  {path} did not answer")
        time.sleep(2)


def check(what, true, got=""):
    if not true:
        bad.append(what)
    print("OK  " if true else "BAD ", what, "" if true else str(got)[:600], flush=True)


def closed(*paths):
    for path in paths:
        s, b = ask("GET", path)
        check("closed without a sign-in: " + path, s in (401, 403), (s, b))


def form(**fields):
    return urllib.parse.urlencode(fields)


def bearer(token):
    return {"Authorization": "Bearer " + token}


# --- what these apps need besides

UPGRADE = {"Connection": "Upgrade", "Upgrade": "websocket", "Sec-WebSocket-Version": "13", "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ=="}


class Visitor:
    """A browser: it keeps cookies and follows redirects. `at` is the path where it ended."""

    def __init__(self):
        self.jar, self.at = {}, ""

    def __call__(self, method, path, body=None, headers=None, follow=True, **how):
        headers = dict(headers or {})
        for _ in range(8):
            h = {"Origin": BASE, "Referer": BASE + path, **headers} if method != "GET" else dict(headers)
            if self.jar:
                h["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.jar.items())
            s, b, r = ask(method, path, body=body, headers=h, raw=True, **how)
            for line in r.headers.get_all("Set-Cookie") or []:
                name, _, value = line.split(";")[0].partition("=")
                self.jar[name.strip()] = value.strip()
            self.at, to = path, r.headers.get("Location")
            if not follow or not to or s not in (301, 302, 303, 307, 308):
                break
            u = urllib.parse.urlsplit(urllib.parse.urljoin(BASE + path, to))
            path = (u.path or "/") + ("?" + u.query if u.query else "")
            if s < 304:
                method, body = "GET", None
                headers.pop("Content-Type", None)
        return s, b


def inside(pattern, text):
    """What a page holds at a place, or nothing."""
    found = re.search(pattern, text)
    return found.group(1) if found else ""


# --- one function per app: `me` is (user, password)


def pgadmin(me):  # the user is an e-mail address
    wait("/login")
    groups = "/browser/server_group/obj/"
    in_page = lambda v: inside(r"csrfToken['\"]?\s*:\s*['\"]([^'\"]+)", v("GET", "/login")[1])
    # It wants its token and a referrer for reading too, so a stranger is tried with both.
    asked = lambda token: {"X-pgA-CSRFToken": token, "Referer": BASE + "/browser/"}

    def enter(password):
        v = Visitor()
        v("POST", "/authenticate/login", headers=FORM, body=form(csrf_token=in_page(v), email=me[0], password=password, internal_button="Login"))
        return v, *v("GET", "/browser/")

    v = Visitor()
    s, b = v("GET", groups, headers=asked(in_page(v)), follow=False)
    check("closed without a sign-in", s in (302, 401) and "CSRF" not in b, (s, b))
    v, s, b = enter("wrong")
    check("wrong password", "/login" in v.at, v.at)
    v, s, b = enter(me[1])
    check("sign-in", s == 200 and "/login" not in v.at, (s, v.at))
    h = asked(inside(r"csrf_token['\"]\]?\s*[:=]\s*['\"]([^'\"]+)", v("GET", "/browser/js/utils.js")[1]))
    if not again:
        s, b = v("POST", groups, headers=h, body={"name": "Kept group"})
        check("test data", s == 200, (s, b))
    s, b = v("GET", groups, headers=h)
    check("still there", "Kept group" in b, (s, b))


def homepage(me):  # a password only
    wait()
    v = Visitor()
    v("GET", "/")
    check("closed without a sign-in", v.at.startswith("/auth/signin"), v.at)
    s, b = v("GET", "/api/services", follow=False)
    check("its services too", s != 200, (s, b))

    def enter(password):
        v = Visitor()
        token = json.loads(v("GET", "/api/auth/csrf")[1])["csrfToken"]
        v("POST", "/api/auth/callback/credentials", headers=FORM, follow=False,
          body=form(csrfToken=token, password=password, callbackUrl=BASE + "/", json="true"))
        return v("GET", "/api/services", follow=False)

    check("wrong password", enter("wrong")[0] != 200)
    s, b = enter(me[1])
    check("sign-in", s == 200 and "My First Group" in b, (s, b))


def glance(me):
    wait("/api/healthz")
    v = Visitor()
    v("GET", "/")
    check("closed without a sign-in", v.at.startswith("/login"), v.at)
    check("its widgets too", status("GET", "/api/pages/home/content/") != 200)
    enter = lambda password: v("POST", "/api/authenticate", body={"username": me[0], "password": password})[0]
    check("wrong password", enter("a-wrong-one") == 401)
    check("sign-in", enter(me[1]) == 200)
    s, b = v("GET", "/api/pages/home/content/")
    check("open with it", s == 200 and "widget" in b, (s, b))


def semaphore(me):
    wait("/api/ping")
    closed("/api/projects", "/api/users", "/api/user")
    v = Visitor()
    enter = lambda password: v("POST", "/api/auth/login", body={"auth": me[0], "password": password})[0]
    check("wrong password", enter("wrong") == 401)
    check("sign-in", enter(me[1]) == 204)
    s, b = v("GET", "/api/user")
    check("is the admin", s == 200 and json.loads(b).get("admin") is True, (s, b))
    if not again:
        s, b = v("POST", "/api/projects", body={"name": "Kept project"})
        check("test data", s == 201, (s, b))
    s, b = v("GET", "/api/projects")
    check("still there", "Kept project" in b, (s, b))


def cloudbeaver(me):
    wait(ok=lambda s: s == 200)
    v = Visitor()

    def gql(query, **values):
        s, b = v("POST", "/api/gql", body={"query": query, "variables": values})
        try:
            return json.loads(b)
        except ValueError:
            return {"errors": b[:200]}

    session = 'mutation { openSession(defaultLocale: "en") { createTime } }'
    for _ in range(90):  # its page is there a little before the rest
        if gql(session).get("data"):
            break
        time.sleep(2)
    c = gql("query { serverConfig { configurationMode anonymousAccessEnabled } }")["data"]["serverConfig"]
    check("set up, and closed without a sign-in", not c["configurationMode"] and not c["anonymousAccessEnabled"], c)
    enter = lambda password: gql('query l($c: Object!) { authLogin(provider: "local", credentials: $c) { authStatus } }',
                                 c={"user": me[0], "password": hashlib.md5(password.encode()).hexdigest().upper()})
    who = lambda: str(gql("query { user: activeUser { userId } }"))
    e = enter(me[1])
    check("sign-in", "errors" not in e and me[0] in who(), e)
    if not again:
        e = gql("mutation m($c: ConnectionConfig!, $p: ID) { createConnection(config: $c, projectId: $p) { id name } }", p="g_GlobalConfiguration",
                c={"name": "Kept connection", "driverId": "postgresql:postgres-jdbc", "configurationType": "MANUAL", "host": "127.0.0.1", "port": "5432", "databaseName": "kept"})
        check("test data", "errors" not in e, e)
    e = gql("query { userConnections { name } }")
    check("still there", "Kept connection" in str(e), e)
    v = Visitor()
    gql(session)
    e = gql("query { userConnections { name } }")
    check("nothing without a sign-in", "Kept connection" not in str(e), e)
    time.sleep(3)  # it refuses a second try at once
    check("wrong password", "errors" in enter("wrong") and me[0] not in who())


def label_studio(me):  # the user is an e-mail address
    wait("/user/login/", ok=lambda s: s == 200)
    closed("/api/projects/", "/api/current-user/whoami")
    token = lambda v, path: inside(r"csrfmiddlewaretoken\"\s+value=\"([^\"]+)", v("GET", path)[1])

    def enter(password):
        v = Visitor()
        v("POST", "/user/login/", headers=FORM, body=form(csrfmiddlewaretoken=token(v, "/user/login/"), email=me[0], password=password))
        return v, *v("GET", "/api/current-user/whoami")

    check("wrong password", enter("wrong")[1] == 401)
    v, s, b = enter(me[1])
    check("sign-in", s == 200 and me[0] in b, (s, b))
    if not again:
        s, b = v("POST", "/api/projects/", headers={"X-CSRFToken": v.jar.get("csrftoken", "")}, body={"title": "Kept project"})
        check("test data", s == 201, (s, b))
    s, b = v("GET", "/api/projects/")
    check("still there", "Kept project" in b, (s, b))
    v = Visitor()
    s, b = v("POST", "/user/signup/", headers=FORM, body=form(csrfmiddlewaretoken=token(v, "/user/signup/"), email="stranger@example.com", password="Stranger-1234"))
    check("nobody else can register", s == 403, s)


def filebrowser(me):
    wait("/health")
    closed("/api/resources/", "/api/users", "/api/settings")
    enter = lambda password: ask("POST", "/api/login", body={"username": me[0], "password": password})
    check("wrong password", enter("wrong")[0] == 403)
    s, b = enter(me[1])
    check("sign-in", s == 200, s)
    h = {"X-Auth": b.strip().strip('"')}
    if not again:
        s, b = ask("POST", "/api/resources/kept.txt?override=true", headers=h, body=b"kept words")
        check("test data", s == 200, (s, b))
    s, b = ask("GET", "/api/raw/kept.txt", headers=h)
    check("still there", b == "kept words", (s, b))


def beszel(me):  # the user is an e-mail address
    wait("/api/health")
    s, b = ask("GET", "/api/beszel/first-run")
    check("nobody else makes the first account", '"firstRun":false' in b.replace(" ", ""), (s, b))
    enter = lambda password, kind="users": ask("POST", f"/api/collections/{kind}/auth-with-password", body={"identity": me[0], "password": password})
    check("wrong password", enter("a-wrong-one")[0] == 400 and enter("a-wrong-one", "_superusers")[0] == 400)
    s, b = enter(me[1])
    check("sign-in", s == 200 and json.loads(b)["record"]["role"] == "admin", (s, b))
    h, user = {"Authorization": json.loads(b)["token"]}, json.loads(b)["record"]["id"]
    check("its settings too (/_/)", enter(me[1], "_superusers")[0] == 200)
    if not again:
        s, b = ask("POST", "/api/collections/systems/records", headers=h, body={"name": "Kept server", "host": "127.0.0.1", "port": "45876", "users": user})
        check("test data", s == 200, (s, b))
    s, b = ask("GET", "/api/collections/systems/records", headers=h)
    check("still there", "Kept server" in b, (s, b))
    s, b = ask("GET", "/api/collections/systems/records")
    check("closed without a sign-in", "Kept server" not in b, (s, b))


def meilisearch(me):  # the password is the master key
    wait("/health")
    closed("/indexes", "/keys", "/stats", "/version", "/tasks")
    check("wrong key", status("GET", "/indexes", headers=bearer("wrong")) == 403)
    h = bearer(me[1])
    check("sign-in", status("GET", "/keys", headers=h) == 200)
    if not again:
        s, b = ask("POST", "/indexes/films/documents?primaryKey=id", headers=h, body=[{"id": 1, "title": "Kept film"}])
        check("test data", s == 202, (s, b))
        time.sleep(4)
    s, b = ask("POST", "/indexes/films/search", headers=h, body={"q": "kep"})
    check("still there, and found", "Kept film" in b, (s, b))


def adminer(me):
    wait()
    closed("/", "/?pgsql=db", "/adminer.css")
    check("wrong password", status("GET", "/", auth=(me[0], "wrong")) == 401)
    s, b = ask("GET", "/", auth=me)
    check("sign-in", s == 200 and "auth[driver]" in b, (s, b))


def librespeed(me):
    wait()
    closed("/", "/backend/garbage.php?ckSize=1", "/backend/empty.php", "/backend/getIP.php")
    check("wrong password", status("GET", "/backend/garbage.php?ckSize=1", auth=(me[0], "wrong")) == 401)
    s, b = ask("GET", "/", auth=me)
    check("sign-in", s == 200 and "LibreSpeed" in b, (s, b[:300]))
    s, b = ask("GET", "/backend/garbage.php?ckSize=2", auth=me)
    check("a download", s == 200 and len(b) > 1_000_000, (s, len(b)))
    check("an upload", status("POST", "/backend/empty.php", auth=me, body=bytes(5 << 20)) == 200)


def marimo(me):  # a password only
    wait("/health")
    closed("/api/status", "/api/files/roots")
    v = Visitor()
    v("GET", "/")
    check("closed without a sign-in", v.at.startswith("/auth/login"), v.at)

    def enter(password):
        v = Visitor()
        v("POST", "/auth/login", headers=FORM, body=form(password=password))
        return v, *v("GET", "/")

    check("wrong password", enter("wrong")[0].at.startswith("/auth/login"))
    v, s, b = enter(me[1])
    check("sign-in", s == 200 and not v.at.startswith("/auth/login"), (s, v.at))
    ws = "/ws?session_id=s_kept01&file=__new__s_kept01"
    check("a notebook opens", v("GET", ws, headers={**UPGRADE, "Origin": BASE})[0] == 101)
    check("not from another page", v("GET", ws, headers={**UPGRADE, "Origin": "https://elsewhere.example"})[0] != 101)
    check("not without a sign-in", status("GET", ws, headers={**UPGRADE, "Origin": BASE}) != 101)
    h = {"Marimo-Server-Token": inside(r'"serverToken":\s*"([^"]+)"', b)}
    s, b = v("POST", "/api/files/list_files", headers=h, body={"path": ""})
    root = json.loads(b).get("root") if s == 200 else ""
    if not again:
        line, data = "----line", b""
        for name, value in (("path", root or ""), ("type", "file"), ("name", "kept.txt")):
            data += f'--{line}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        data += f'--{line}\r\nContent-Disposition: form-data; name="file"; filename="kept.txt"\r\nContent-Type: text/plain\r\n\r\nkept words\r\n--{line}--\r\n'.encode()
        s, b = v("POST", "/api/files/create", headers={**h, "Content-Type": "multipart/form-data; boundary=" + line}, body=data)
        check("test data", s == 200 and '"success":true' in b.replace(" ", ""), (s, b))
    s, b = v("POST", "/api/files/list_files", headers=h, body={"path": ""})
    check("still there", "kept.txt" in b, (s, b))


def gatus(me):
    wait()
    closed("/", "/api/v1/endpoints/statuses", "/health")
    check("wrong password", status("GET", "/", auth=(me[0], "wrong")) == 401)
    check("sign-in", status("GET", "/", auth=me) == 200)
    for _ in range(45):
        s, b = ask("GET", "/api/v1/endpoints/statuses", auth=me)
        if '"results"' in b:
            break
        time.sleep(2)
    check("it checks the example", '"Example"' in b and '"results"' in b, (s, b))


def grist(me):  # the user is an e-mail address
    wait("/status", ok=lambda s: s == 200)
    j = {"X-Requested-With": "XMLHttpRequest"}
    check("nobody else makes documents", status("POST", "/api/docs", headers=j, body={}) == 403)
    check("the way in asks", status("GET", "/auth/login?next=/") == 401 and status("GET", "/auth/login?next=/", auth=(me[0], "wrong")) == 401)
    for path in ("/auth/login", "/auth/login/", "/auth//login", "/AUTH/LOGIN", "/auth/%6cogin", "/o/docs/auth/login", "/"):
        v = Visitor()
        v("GET", path, headers={"X-Forwarded-User": me[0]}, follow=False)
        s, b = v("GET", "/api/profile/user", headers={"X-Forwarded-User": me[0]}, follow=False)
        check("a name that a visitor writes himself does not count: " + path, me[0] not in b, (s, b))
    v = Visitor()
    s, b = v("GET", "/auth/login?next=/", auth=me)
    check("sign-in", s == 200, (s, b))
    s, b = v("GET", "/api/profile/user")
    check("open with it", me[0] in b, (s, b))
    spaces = []
    for one in json.loads(v("GET", "/api/orgs", headers=j)[1]):
        s, b = v("GET", f"/api/orgs/{one['id']}/workspaces", headers=j)
        if s == 200 and json.loads(b):
            spaces = json.loads(b)
            break
    if not again:
        s, b = v("POST", f"/api/workspaces/{spaces[0]['id']}/docs", headers=j, body={"name": "Kept document"})
        check("a document", s == 200, (s, b))
        doc = json.loads(b)
        s, b = v("POST", f"/api/docs/{doc}/apply", headers=j, timeout=120, body=[
            ["AddTable", "T", [{"id": "A", "type": "Numeric"}, {"id": "B", "isFormula": True, "formula": "$A * 2"}]], ["AddRecord", "T", None, {"A": 21}]])
        check("test data", s == 200, (s, b))
    else:
        doc = next((d["id"] for w in spaces for d in w["docs"] if d["name"] == "Kept document"), "none")
    s, b = v("GET", f"/api/docs/{doc}/tables/T/records", headers=j, timeout=120)
    check("still there, and computed", s == 200 and "42" in b, (s, b))
    check("closed without a sign-in", status("GET", f"/api/docs/{doc}/tables/T/records", headers=j) in (401, 403, 404))


if __name__ == "__main__":
    words = [w for w in sys.argv[1:] if w != "--again"]
    if len(words) != 4:
        sys.exit(__doc__)
    again, BASE = "--again" in sys.argv, words[1].rstrip("/")
    globals()[words[0].replace("-", "_")]((words[2], words[3]))
    print("BAD: " + "; ".join(bad) if bad else "all right")
    sys.exit(1 if bad else 0)
