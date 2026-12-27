#!/usr/bin/env python3
"""Goes into an app the way a person does, and looks whether anybody else could.

    python3 -I signin-a.py <slug> <address> <user> <password> [--again]

For an app whose first visitor makes the account, user and password do not matter: the check makes the account itself. A little test data
stays in the app; with --again it has to be there still (after a restart or an update). Exit 0: all right.
INSECURE=1 skips the check of the certificate. AS=<public address>: the app is reached at <address>, but knows itself by this one.

From the line "what these apps need besides" on, it can go into the gate's file as it is: it uses BASE, FORM, again, connect,
check, closed, wait, form and bearer from there.
"""
import base64, html, http.client, json, os, re, ssl, sys, time, urllib.parse

again, bad = False, []
FORM = {"Content-Type": "application/x-www-form-urlencoded"}


def connect(timeout=60):
    u = urllib.parse.urlsplit(BASE)
    if u.scheme == "http":
        return http.client.HTTPConnection(u.hostname, u.port or 80, timeout=timeout)
    trust = ssl._create_unverified_context() if os.environ.get("INSECURE") else None
    return http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=timeout, context=trust)


def wait(path="/", seconds=300, ok=lambda s: s < 500):
    end = time.time() + seconds
    while True:
        try:
            s, b = visit("GET", path)
            if ok(s):
                return b
        except OSError as e:
            print("  waits:", e, flush=True)
        if time.time() > end:
            sys.exit(f"BAD  {path} did not answer")
        time.sleep(3)


def check(what, true, got=""):
    if not true:
        bad.append(what)
    print("OK  " if true else "BAD ", what, "" if true else str(got)[:700], flush=True)
    return true


def closed(*paths):
    for path in paths:
        s, b = visit("GET", path)
        check("closed without a sign-in: " + path, s in (401, 403), (s, b))


def form(**fields):
    return urllib.parse.urlencode(fields)


def bearer(token):
    return {"Authorization": "Bearer " + token}


# --- what these apps need besides
import html, re  # noqa: E402

AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"
MAIL, SECRET = "someone@example.com", "Kept-Password-2026"  # the first visitor


def site():
    """The address by which the app knows itself."""
    return os.environ.get("AS", BASE).rstrip("/")


class Person:
    """A browser: it keeps cookies and follows redirects."""

    def __init__(self):
        self.cookies = {}

    def ask(self, method, path, body=None, headers=None, follow=6, timeout=90):
        h = {"Host": urllib.parse.urlsplit(site()).netloc, "User-Agent": AGENT, "Accept": "*/*", **(headers or {})}
        if site() != BASE:  # what the router adds
            h |= {"X-Forwarded-Proto": urllib.parse.urlsplit(site()).scheme, "X-Forwarded-Host": h["Host"], "X-Forwarded-For": "203.0.113.9"}
        if method != "GET":
            h.setdefault("Origin", site())
            h.setdefault("Referer", site() + "/")
        if self.cookies:
            h["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
            h.setdefault("Content-Type", "application/json")
        c = connect(timeout)
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        text = r.read().decode("utf-8", "replace")
        print(" ", method, path[:90], "->", r.status, flush=True)
        for line in r.headers.get_all("Set-Cookie") or []:
            name, _, value = line.split(";")[0].partition("=")
            if not value or "max-age=0" in line.lower() or "=thu, 01 jan 1970" in line.lower():
                self.cookies.pop(name.strip(), None)
            else:
                self.cookies[name.strip()] = value
        to = r.headers.get("Location")
        if follow and to and r.status in (301, 302, 303, 307, 308):
            u = urllib.parse.urlsplit(urllib.parse.urljoin(site() + path, to))
            keep = r.status in (307, 308)
            return self.ask(method if keep else "GET", (u.path or "/") + ("?" + u.query if u.query else ""),
                            body if keep else None, headers if keep else None, follow - 1, timeout)
        return r.status, text


def visit(method, path, **how):
    """What somebody gets who has never been here."""
    return Person().ask(method, path, **how)


def basic(user, password):
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()}


def of(text, *keys):
    """The value at a place in an answer, or None."""
    try:
        at = json.loads(text)
        for key in keys:
            at = at[key]
        return at
    except (ValueError, KeyError, IndexError, TypeError):
        return None


def fields(page):
    """What the inputs of a page hold."""
    found = {}
    for tag in re.findall(r"<input\b[^>]*>", page, re.S):
        a = dict(re.findall(r'([\w:-]+)="([^"]*)"', tag))
        if "name" in a and (a.get("type") not in ("checkbox", "radio") or "checked" in tag):
            found[a["name"]] = html.unescape(a.get("value", ""))
    for name, options in re.findall(r'<select\b[^>]*\bname="([^"]*)"[^>]*>(.*?)</select>', page, re.S):
        values = re.findall(r"<option\b[^>]*>", options)
        chosen = [o for o in values if "selected" in o] or values
        value = re.search(r'value="([^"]*)"', chosen[0]) if chosen else None
        found[name] = html.unescape(value[1]) if value else ""
    return found


def next_auth(p, at, **credentials):
    """The sign-in of NextAuth; the e-mail address or name of who is signed in then."""
    s, b = p.ask("GET", at + "/csrf")
    p.ask("POST", at + "/callback/credentials", follow=0, headers=FORM,
          body=form(csrfToken=of(b, "csrfToken") or "", callbackUrl=site(), json="true", **credentials))
    s, b = p.ask("GET", at + "/session")
    return of(b, "user")


# --- one function per app: `me` is (user, password)


def wikijs(me):
    wait("/_live")
    s, b = visit("GET", "/_api/sites/" + urllib.parse.urlsplit(site()).hostname)
    its = of(b, "id")
    check("its site", its, (s, b))
    s, b = visit("GET", f"/_api/sites/{its}/auth/strategies")
    way = of(b, 0, "id")
    login = f"/_api/sites/{its}/auth/login"
    s, _ = visit("PUT", login, body={"strategyId": way, "username": me[0], "password": "12345678"})
    check("wrong password", s >= 400, s)
    p = Person()
    s, b = p.ask("PUT", login, body={"strategyId": way, "username": me[0], "password": me[1]})
    check("sign-in", s == 200 and of(b, "ok"), (s, b))
    s, b = p.ask("GET", "/_api/users/whoami")
    check("it is the admin", s == 200 and me[0] in b, (s, b))


def keycloak(me):
    wait("/realms/master")
    token = "/realms/master/protocol/openid-connect/token"
    get = lambda password: visit("POST", token, headers=FORM, body=form(grant_type="password", client_id="admin-cli", username=me[0], password=password))
    check("wrong password", get("admin")[0] in (400, 401))
    s, b = get(me[1])
    check("sign-in", s == 200, (s, b))
    h = bearer(of(b, "access_token") or "")
    if again:
        check("still there", visit("GET", "/admin/realms/kept", headers=h)[0] == 200)
    else:
        s, b = visit("POST", "/admin/realms", headers=h, body={"realm": "kept", "enabled": True})
        check("test data", s == 201, (s, b))
    s, b = visit("GET", "/realms/master/.well-known/openid-configuration")
    check("its own address", of(b, "issuer") == site() + "/realms/master", b)


def nodebb(me):
    wait("/api/config", ok=lambda s: s == 200)
    p = Person()

    def write(path, body):
        token = of(p.ask("GET", "/api/config")[1], "csrf_token")
        return p.ask("POST", path, headers={"x-csrf-token": str(token)}, body=body)

    s, b = write("/api/v3/utilities/login", {"username": me[0], "password": "not-this-one"})
    check("wrong password", s >= 400, (s, b))
    s, b = write("/api/v3/utilities/login", {"username": me[0], "password": me[1]})
    check("sign-in", s == 200 and of(b, "response", "uid") == 1, (s, b))
    check("it is the admin", p.ask("GET", "/api/admin/dashboard")[0] == 200)
    if again:
        s, b = p.ask("GET", "/api/recent")
        check("still there", "Kept topic" in b, b)
    else:
        s, b = write("/api/v3/topics", {"cid": 2, "title": "Kept topic", "content": "Something that has to stay."})
        check("test data", s == 200, (s, b))


def langfuse(me):
    wait("/api/public/health", ok=lambda s: s == 200)
    s, b = visit("POST", "/api/auth/signup", body={"name": "Visitor", "email": "visitor@example.com", "password": "Visitor-2026!x"})
    check("nobody else can sign up", s >= 400, (s, b))
    check("wrong password", not next_auth(Person(), "/api/auth", email=me[0], password="not-this-one"))
    p = Person()
    user = next_auth(p, "/api/auth", email=me[0], password=me[1])
    check("sign-in", user and user.get("email") == me[0], user)
    s, b = p.ask("GET", "/api/public/ready")
    check("its databases", s == 200, (s, b))


def rocketchat(me):
    wait("/api/info", ok=lambda s: s == 200)
    s, b = visit("POST", "/api/v1/users.register", body={"username": "visitor", "email": "visitor@example.com", "pass": SECRET, "name": "Visitor"})
    check("nobody else can sign up", not of(b, "success"), (s, b))
    check("wrong password", visit("POST", "/api/v1/login", body={"user": me[0], "password": "not-this-one"})[0] == 401)
    s, b = visit("POST", "/api/v1/login", body={"user": me[0], "password": me[1]})
    check("sign-in", s == 200, (s, b))
    h = {"X-Auth-Token": str(of(b, "data", "authToken")), "X-User-Id": str(of(b, "data", "userId"))}
    s, b = visit("GET", "/api/v1/me", headers=h)
    check("it is the admin", "admin" in (of(b, "roles") or []), b)
    if again:
        s, b = visit("GET", "/api/v1/channels.info?roomName=kept", headers=h)
        check("still there", s == 200, (s, b))
    else:
        s, b = visit("POST", "/api/v1/channels.create", headers=h, body={"name": "kept"})
        check("test data", s == 200, (s, b))


def invoice_ninja(me):
    wait("/", ok=lambda s: s == 200)
    x = {"X-Requested-With": "XMLHttpRequest"}
    login = lambda password: visit("POST", "/api/v1/login", headers=x, body={"email": me[0], "password": password})
    check("wrong password", login("not-this-one")[0] >= 400)
    s, b = login(me[1])
    check("sign-in", s == 200, (s, b))
    h = {**x, "X-API-TOKEN": str(of(b, "data", 0, "token", "token"))}
    if again:
        s, b = visit("GET", "/api/v1/clients", headers=h)
        check("still there", "Kept client" in b, (s, b))
    else:
        s, b = visit("POST", "/api/v1/clients", headers=h, body={"name": "Kept client"})
        check("test data", s == 200, (s, b))


def authentik(me):
    flow = "/api/v3/flows/executor/default-authentication-flow/?query="
    wait(flow, ok=lambda s: s == 200)

    def login(password):
        p = Person()
        p.ask("GET", flow)
        p.ask("POST", flow, body={"component": "ak-stage-identification", "uid_field": me[0]})
        s, b = p.ask("POST", flow, body={"component": "ak-stage-password", "password": password})
        return p, b

    p, b = login("not-this-one")
    check("wrong password", p.ask("GET", "/api/v3/core/users/me/")[0] == 403)
    for _ in range(20):  # the worker sets the first account up in the background
        p, b = login(me[1])
        if of(b, "component") == "xak-flow-redirect":
            break
        time.sleep(10)
    s, b = p.ask("GET", "/api/v3/core/users/me/")
    check("sign-in", s == 200 and me[0] in b, (s, b))
    check("it is the admin", of(b, "user", "is_superuser"), b)
    token = {"X-authentik-CSRF": p.cookies.get("authentik_csrf", "")}
    if again:
        s, b = p.ask("GET", "/api/v3/core/groups/?search=Kept")
        check("still there", "Kept group" in b, (s, b))
        s, b = p.ask("GET", "/api/v3/admin/file/?search=kept")
        check("the uploaded file is still there", "kept.txt" in b, (s, b))
    else:
        s, b = p.ask("POST", "/api/v3/core/groups/", headers=token, body={"name": "Kept group"})
        check("test data", s == 201, (s, b))
        file = ('--kept\r\nContent-Disposition: form-data; name="name"\r\n\r\nkept.txt\r\n'
                '--kept\r\nContent-Disposition: form-data; name="file"; filename="kept.txt"\r\nContent-Type: text/plain\r\n\r\nkept\r\n--kept--\r\n')
        s, b = p.ask("POST", "/api/v3/admin/file/", headers=token | {"Content-Type": "multipart/form-data; boundary=kept"}, body=file)
        check("upload", s == 200, (s, b))


def langflow(me):
    wait("/health", ok=lambda s: s == 200)
    login = lambda user, password: visit("POST", "/api/v1/login", headers=FORM, body=form(username=user, password=password))
    check("wrong password", login(me[0], "langflow")[0] >= 400)
    s, b = visit("POST", "/api/v1/users/", body={"username": "visitor", "password": SECRET})
    check("nobody else gets in", login("visitor", SECRET)[0] >= 400, (s, b))
    s, b = login(*me)
    check("sign-in", s == 200, (s, b))
    h = bearer(of(b, "access_token") or "")
    closed("/api/v1/flows/")
    if again:
        s, b = visit("GET", "/api/v1/flows/?get_all=true", headers=h)
        check("still there", "Kept flow" in b, (s, b))
    else:
        s, b = visit("POST", "/api/v1/flows/", headers=h, body={"name": "Kept flow", "data": {"nodes": [], "edges": []}})
        check("test data", s in (200, 201), (s, b))


def infisical(me):
    wait("/api/status", ok=lambda s: s == 200)
    s, b = visit("GET", "/api/v1/admin/config")
    if again:
        return check("still there", of(b, "config", "initialized"), b)
    check("it asks for the token", of(b, "config", "isInstanceSetupTokenRequired"), b)
    new = {"email": MAIL, "password": SECRET + "!x", "firstName": "Someone"}
    for token in ({}, {"setupToken": "wrong"}):
        s, b = visit("POST", "/api/v1/admin/signup", body={**new, **token})
        check("closed without the token", s >= 400, (s, b))
    s, b = visit("POST", "/api/v1/admin/signup", body={**new, "setupToken": me[1]})
    check("sign-in", s == 200, (s, b))
    s, b = visit("POST", "/api/v1/admin/signup", body={**new, "email": "visitor@example.com", "setupToken": me[1]})
    check("only once", s >= 400, (s, b))


def rsshub(me):
    wait("/", ok=lambda s: s == 200)
    closed("/test/1", "/test/1?key=wrong")
    s, b = visit("GET", "/test/1?key=" + me[1])
    check("a feed with the key", s == 200 and "<rss" in b, (s, b))


def gitea(me):
    wait("/api/healthz", ok=lambda s: s == 200)
    if not again:
        p = Person()
        s, b = p.ask("GET", "/user/sign_up")
        s, b = p.ask("POST", "/user/sign_up", headers=FORM, body=form(
            **{k: v for k, v in fields(b).items() if k == "_csrf"}, user_name="someone", email=MAIL, password=SECRET, retype=SECRET))
        check("the first account", s == 200, (s, b))
    h = basic("someone", SECRET)
    s, b = visit("GET", "/api/v1/user", headers=h)
    check("it is the admin", of(b, "is_admin"), (s, b))
    if again:
        check("still there", visit("GET", "/api/v1/repos/someone/kept", headers=h)[0] == 200)
    else:
        s, b = visit("POST", "/api/v1/user/repos", headers=h, body={"name": "kept", "auto_init": True})
        check("test data", s == 201 and of(b, "clone_url") == site() + "/someone/kept.git", (s, b))


def linkwarden(me):
    wait("/login", ok=lambda s: s == 200)
    if not again:
        s, b = visit("POST", "/api/v1/users", body={"name": "Someone", "username": "someone", "password": SECRET})
        check("the first account", s in (200, 201), (s, b))
    check("wrong password", not next_auth(Person(), "/api/v1/auth", username="someone", password="not-this-one"))
    p = Person()
    user = next_auth(p, "/api/v1/auth", username="someone", password=SECRET)
    check("sign-in", user, user)
    if again:
        s, b = p.ask("GET", "/api/v1/search")
        check("still there", "example.com" in b, (s, b))
    else:
        s, b = p.ask("POST", "/api/v1/links", body={"url": "https://example.com", "name": "Kept link"})
        check("test data", s == 200, (s, b))


def activepieces(me):
    wait("/api/v1/flags", ok=lambda s: s == 200)
    new = {"email": MAIL, "password": SECRET, "firstName": "Some", "lastName": "One", "trackEvents": False, "newsLetter": False}
    if not again:
        s, b = visit("POST", "/api/v1/authentication/sign-up", body=new)
        check("the first account", s == 200, (s, b))
        s, b = visit("POST", "/api/v1/authentication/sign-up", body={**new, "email": "visitor@example.com"})
        check("nobody else can sign up", s >= 400, (s, b))
    s, b = visit("POST", "/api/v1/authentication/sign-in", body={"email": MAIL, "password": SECRET})
    check("sign-in", s == 200, (s, b))
    h, project = bearer(of(b, "token") or ""), of(b, "projectId")
    if again:
        s, b = visit("GET", f"/api/v1/flows?projectId={project}", headers=h)
        check("still there", "Kept flow" in b, (s, b))
    else:
        s, b = visit("POST", "/api/v1/flows", headers=h, body={"displayName": "Kept flow", "projectId": project})
        check("test data", s == 201, (s, b))


def docuseal(me):
    wait("/", ok=lambda s: s == 200)

    def send(p, page, to, **more):
        s, b = p.ask("GET", page)
        return p.ask("POST", to, headers=FORM, body=urllib.parse.urlencode({"authenticity_token": fields(b).get("authenticity_token", ""), **more}))

    if not again:
        s, b = send(Person(), "/setup", "/setup", **{
            "user[first_name]": "Some", "user[last_name]": "One", "user[email]": MAIL, "user[password]": SECRET,
            "account[name]": "Kept company", "account[timezone]": "UTC", "account[locale]": "en-US", "encrypted_config[value]": site()})
        check("the first account", s == 200, (s, b))
    s, b = visit("GET", "/setup")
    check("nobody else can set it up", "account[name]" not in b, (s, b))
    p = Person()
    s, b = send(p, "/sign_in", "/sign_in", **{"user[email]": MAIL, "user[password]": SECRET})
    s, b = p.ask("GET", "/settings/account")
    check("sign-in", s == 200 and "Kept company" in b, (s, b))


def glitchtip(me):
    wait("/_health/", ok=lambda s: s == 200)
    at = "/_allauth/browser/v1/"

    def send(p, path, body):
        p.ask("GET", at + "config")
        return p.ask("POST", path, headers={"X-CSRFToken": p.cookies.get("csrftoken", "")}, body=body)

    if not again:
        s, b = send(Person(), at + "auth/signup", {"email": MAIL, "password": SECRET})
        check("the first account", s == 200, (s, b))
        s, b = send(Person(), at + "auth/signup", {"email": "visitor@example.com", "password": SECRET})
        check("nobody else can sign up", s >= 400, (s, b))
    p = Person()
    s, b = send(p, at + "auth/login", {"email": MAIL, "password": SECRET})
    check("sign-in", s == 200, (s, b))
    if again:
        s, b = p.ask("GET", "/api/0/organizations/")
        check("still there", "Kept" in b, (s, b))
    else:
        s, b = send(p, "/api/0/organizations/", {"name": "Kept"})
        check("test data", s == 201, (s, b))


def immich(me):
    wait("/api/server/ping", ok=lambda s: s == 200)
    new = {"email": MAIL, "password": SECRET, "name": "Someone"}
    if not again:
        s, b = visit("POST", "/api/auth/admin-sign-up", body=new)
        check("the first account", s == 201, (s, b))
        check("only once", visit("POST", "/api/auth/admin-sign-up", body={**new, "email": "visitor@example.com"})[0] >= 400)
    s, b = visit("POST", "/api/auth/login", body={"email": MAIL, "password": SECRET})
    check("sign-in", s == 201, (s, b))
    h = bearer(of(b, "accessToken") or "")
    if again:
        s, b = visit("GET", "/api/albums", headers=h)
        check("still there", "Kept album" in b, (s, b))
    else:
        s, b = visit("POST", "/api/albums", headers=h, body={"albumName": "Kept album"})
        check("test data", s == 201, (s, b))


def wekan(me):
    wait("/", ok=lambda s: s == 200)
    if not again:
        s, b = visit("POST", "/users/register", body={"username": "someone", "email": MAIL, "password": SECRET})
        check("the first account", s == 200, (s, b))
    s, b = visit("POST", "/users/login", body={"username": "someone", "password": SECRET})
    check("sign-in", s == 200, (s, b))
    h, me = bearer(of(b, "token") or ""), of(b, "id")
    s, b = visit("GET", "/api/user", headers=h)
    check("it is the admin", of(b, "isAdmin"), (s, b))
    if again:
        s, b = visit("GET", f"/api/users/{me}/boards", headers=h)
        check("still there", "Kept board" in b, (s, b))
    else:
        s, b = visit("POST", "/api/boards", headers=h, body={"title": "Kept board", "owner": me, "permission": "private"})
        check("test data", s == 200, (s, b))


def twenty(me):
    wait("/healthz", ok=lambda s: s == 200)

    def query(text, token=None, **variables):
        s, b = visit("POST", "/metadata", headers=bearer(token) if token else {}, body={"query": text, "variables": variables})
        return of(b, "data") or {}, b

    if not again:
        got, b = query("mutation($e: String!, $p: String!) { signUp(email: $e, password: $p) { tokens { accessOrWorkspaceAgnosticToken { token } } } }", e=MAIL, p=SECRET)
        check("the first account", got.get("signUp"), b)
        token = of(b, "data", "signUp", "tokens", "accessOrWorkspaceAgnosticToken", "token")
        got, b = query("mutation { signUpInNewWorkspace(input: { displayName: \"Kept\" }) { loginToken { token } workspace { id } } }", token)
        check("its workspace", got.get("signUpInNewWorkspace"), b)
        got, b = query("mutation($e: String!, $p: String!) { signUp(email: $e, password: $p) { tokens { accessOrWorkspaceAgnosticToken { token } } } }", e="visitor@example.com", p=SECRET)
        token = of(b, "data", "signUp", "tokens", "accessOrWorkspaceAgnosticToken", "token")
        got, b = query("mutation { signUpInNewWorkspace(input: { displayName: \"Kept\" }) { loginToken { token } workspace { id } } }", token)
        check("nobody else gets a workspace", not got.get("signUpInNewWorkspace"), b)
    got, b = query("mutation($e: String!, $p: String!, $o: String!) { getLoginTokenFromCredentials(email: $e, password: $p, origin: $o) { loginToken { token } } }", e=MAIL, p=SECRET, o=site())
    check("sign-in", got.get("getLoginTokenFromCredentials"), b)


def penpot(me):
    at = "/api/main/methods/"
    wait("/readyz", ok=lambda s: s < 500)
    h = {"Accept": "application/json"}
    for _ in range(60):  # the page is there before what is behind it
        if visit("GET", at + "get-profile", headers=h)[0] < 500:
            break
        time.sleep(3)
    if not again:
        s, b = visit("POST", at + "prepare-register-profile", headers=h, body={"email": MAIL, "password": SECRET, "fullname": "Some One"})
        check("a new account", s == 200, (s, b))
        s, b = visit("POST", at + "register-profile", headers=h, body={"token": of(b, "token")})
        check("is made at once", s == 200, (s, b))
    p = Person()
    s, b = p.ask("POST", at + "login-with-password", headers=h, body={"email": MAIL, "password": SECRET})
    check("sign-in", s == 200, (s, b))
    s, b = p.ask("GET", at + "get-profile", headers=h)
    check("it is me", MAIL in b, (s, b))
    team = of(b, "defaultTeamId") or of(b, "default-team-id")
    if again:
        s, b = p.ask("GET", at + "get-projects?team-id=" + str(team), headers=h)
        check("still there", "Kept project" in b, (s, b))
    else:
        s, b = p.ask("POST", at + "create-project", headers=h, body={"team-id": team, "name": "Kept project"})
        check("test data", s == 200, (s, b))


def affine(me):
    wait("/info", ok=lambda s: s == 200)
    if not again:
        s, b = visit("POST", "/api/setup/create-admin-user", body={"email": MAIL, "password": SECRET, "name": "Someone"})
        check("the first account", s in (200, 201), (s, b))
    s, b = visit("POST", "/api/setup/create-admin-user", body={"email": "visitor@example.com", "password": SECRET})
    check("only once", s >= 400, (s, b))
    p = Person()
    s, b = p.ask("POST", "/api/auth/sign-in", body={"email": MAIL, "password": SECRET})
    check("sign-in", s in (200, 201), (s, b))
    s, b = p.ask("GET", "/api/auth/session")
    check("it is me", MAIL in b, (s, b))


def calcom(me):
    wait("/auth/login", ok=lambda s: s == 200)
    new = {"username": "someone", "full_name": "Some One", "email_address": MAIL, "password": SECRET}
    if not again:
        s, b = visit("POST", "/api/auth/setup", body=new)
        check("the first account", s == 200, (s, b))
    s, b = visit("POST", "/api/auth/setup", body={**new, "email_address": "visitor@example.com"})
    check("only once", s >= 400, (s, b))
    user = next_auth(Person(), "/api/auth", email=MAIL, password=SECRET, totpCode="", backupCode="")
    check("sign-in", user and user.get("email") == MAIL, user)


def librechat(me):
    wait("/health", ok=lambda s: s == 200)
    if not again:
        s, b = visit("POST", "/api/auth/register", body={"name": "Some One", "username": "someone", "email": MAIL, "password": SECRET, "confirm_password": SECRET})
        check("the first account", s == 200, (s, b))
    s, b = visit("POST", "/api/auth/login", body={"email": MAIL, "password": SECRET})
    check("sign-in", s == 200, (s, b))
    s, b = visit("GET", "/api/user", headers=bearer(of(b, "token") or ""))
    check("it is the admin", of(b, "role") == "ADMIN", (s, b))


def joplin_server(me):
    wait("/api/ping", ok=lambda s: s == 200)
    login = lambda password: visit("POST", "/api/sessions", body={"email": me[0], "password": password})
    check("wrong password", login("not-this-one")[0] == 403)
    s, b = login(me[1])
    check("sign-in", s == 200, (s, b))
    h = {"X-API-AUTH": str(of(b, "id"))}
    if again:
        s, b = visit("GET", "/api/items/root:/kept.txt:/content", headers=h)
        check("still there", "Something that stays" in b, (s, b))
    else:
        s, b = visit("PUT", "/api/items/root:/kept.txt:/content", headers={**h, "Content-Type": "application/octet-stream"}, body=b"Something that stays")
        check("test data", s == 200, (s, b))


def matomo(me):
    b = wait("/", ok=lambda s: s == 200)
    if not again:
        check("the wizard", "Installation" in b or "action=systemCheck" in b, b)
        p, at = Person(), "/index.php?action="
        p.ask("GET", at + "systemCheck")
        s, b = p.ask("GET", at + "databaseSetup")
        f = fields(b)
        check("the database is filled in", f.get("host") == "db" and f.get("username") and f.get("password") and f.get("dbname"), f)
        s, b = p.ask("POST", at + "databaseSetup", headers=FORM, body=urllib.parse.urlencode(f))  # and on to the tables
        s, b = p.ask("GET", at + "setupSuperUser")
        f = {**fields(b), "login": "someone", "password": SECRET, "password_bis": SECRET, "email": MAIL}
        s, b = p.ask("POST", at + "setupSuperUser", headers=FORM, body=urllib.parse.urlencode(f))
        f = {**fields(b), "siteName": "Kept site", "url": "https://example.com", "timezone": "Asia/Jakarta"}
        check("the first account", "siteName" in fields(b), (s, b))
        s, b = p.ask("POST", at + "firstWebsiteSetup", headers=FORM, body=urllib.parse.urlencode(f))
        s, b = p.ask("GET", at + "finished")
        s, b = p.ask("POST", at + "finished", headers=FORM, body=urllib.parse.urlencode(fields(b)))
        check("the wizard ends", "form_password" in b, (s, b))
    check("nobody else can set it up", "siteName" not in visit("GET", "/index.php?module=Installation&action=setupSuperUser")[1])

    def login(password):
        p = Person()
        s, b = p.ask("GET", "/index.php?module=Login")
        # The page has a second form, for a new password: only what the first one holds is sent.
        p.ask("POST", "/index.php?module=Login", headers=FORM, body=form(form_login="someone", form_password=password, form_redirect="",
                                                                        form_nonce=fields(b).get("form_nonce", "")))
        return p.ask("GET", "/index.php?module=CoreHome&action=index&idSite=1&period=day&date=today")

    check("wrong password", "form_password" in login("not-this-one")[1])
    s, b = login(SECRET)
    check("sign-in", s == 200 and "form_password" not in b and "Kept site" in b, (s, b))


def hoppscotch(me):
    wait("/", ok=lambda s: s == 200)
    wait("/backend/ping", ok=lambda s: s == 200)  # the page is there before what is behind it
    for path in ("/admin", "/backend/ping"):
        s, b = visit("GET", path)
        check(path, s == 200, (s, b))


if __name__ == "__main__":
    words = [w for w in sys.argv[1:] if w != "--again"]
    if len(words) != 4:
        sys.exit(__doc__)
    again, BASE = "--again" in sys.argv, words[1].rstrip("/")
    globals()[words[0].replace("-", "_")]((words[2], words[3]))
    print("BAD: " + "; ".join(bad) if bad else "all right")
    sys.exit(1 if bad else 0)
