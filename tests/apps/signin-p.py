#!/usr/bin/env python3
"""Goes into an app the way a person does, and looks whether anybody else could.

    python3 -I signin-p.py <slug> <address> <user> <password> [--again]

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
MAIL, SECRET = "someone@example.com", "Kept-And-Long-2026"  # the first visitor; Ghost takes nothing with "password" in it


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


def token(page, name="_token"):
    return fields(page).get(name, "")


def actual(me):
    wait("/account/needs-bootstrap", ok=lambda s: s == 200)
    if not again:
        s, b = visit("POST", "/account/bootstrap", body={"password": SECRET})
        check("the first visitor sets the password", of(b, "data", "token"), (s, b))
    s, b = visit("POST", "/account/bootstrap", body={"password": "Another-one-2026"})
    check("nobody else can set it", not of(b, "data", "token"), (s, b))
    check("wrong password", not of(visit("POST", "/account/login", body={"loginMethod": "password", "password": "not-this-one"})[1], "data", "token"))
    s, b = visit("POST", "/account/login", body={"loginMethod": "password", "password": SECRET})
    got = of(b, "data", "token")
    check("sign-in", got, (s, b))
    s, b = visit("GET", "/account/validate", headers={"X-ACTUAL-TOKEN": str(got)})
    check("it is me", of(b, "data", "validated"), (s, b))


def bookstack(me):
    wait("/login", ok=lambda s: s == 200)

    def login(password):
        p = Person()
        s, b = p.ask("GET", "/login")
        p.ask("POST", "/login", headers=FORM, body=form(_token=token(b), email=me[0], password=password))
        return p, *p.ask("GET", "/my-account/profile")

    check("wrong password", me[0] not in login("not-this-one")[2] or "/login" in login("not-this-one")[2])
    p, s, b = login(me[1])
    check("sign-in", s == 200 and "/logout" in b, (s, b))
    if again:
        s, b = p.ask("GET", "/books")
        check("still there", "Kept book" in b, (s, b))
    else:
        s, b = p.ask("GET", "/create-book")
        s, b = p.ask("POST", "/books", headers=FORM, body=form(_token=token(b), name="Kept book", description="It has to stay."))
        check("test data", s == 200 and "Kept book" in b, (s, b))


def chatwoot(me):
    wait("/api", ok=lambda s: s == 200)
    if not again:
        p = Person()
        s, b = p.ask("GET", "/installation/onboarding")
        s, b = p.ask("POST", "/installation/onboarding", headers=FORM, body=urllib.parse.urlencode({
            "authenticity_token": token(b, "authenticity_token"), "user[name]": "Someone", "user[company]": "Kept", "user[email]": MAIL,
            "user[password]": SECRET}))
        check("the first visitor makes the account", s == 200, (s, b))
    s, b = visit("POST", "/api/v1/accounts", body={"account_name": "Visitor", "email": "visitor@example.com", "user_full_name": "Visitor", "password": SECRET})
    check("nobody else can sign up", s >= 400, (s, b))
    check("wrong password", visit("POST", "/auth/sign_in", body={"email": MAIL, "password": "not-this-one"})[0] == 401)
    s, b = visit("POST", "/auth/sign_in", body={"email": MAIL, "password": SECRET})
    check("sign-in", s == 200 and of(b, "data", "access_token"), (s, b))
    s, b = visit("GET", "/api/v1/profile", headers={"api_access_token": str(of(b, "data", "access_token"))})
    check("it is me", of(b, "email") == MAIL, (s, b))


def code_server(me):
    wait("/healthz", ok=lambda s: s == 200)

    def login(password):
        p = Person()
        p.ask("POST", "/login", headers=FORM, body=form(password=password))
        return p.ask("GET", "/")

    check("closed without a sign-in", "workbench" not in visit("GET", "/")[1])
    check("wrong password", "workbench" not in login("not-this-one")[1])
    s, b = login(me[1])
    check("sign-in", s == 200 and "workbench" in b, (s, b))


def directus(me):
    wait("/server/ping", ok=lambda s: s == 200)  # its health is told to nobody who has not signed in
    closed("/users")
    check("wrong password", visit("POST", "/auth/login", body={"email": me[0], "password": "not-this-one"})[0] == 401)
    s, b = visit("POST", "/auth/login", body={"email": me[0], "password": me[1]})
    check("sign-in", s == 200, (s, b))
    s, b = visit("GET", "/users/me", headers=bearer(str(of(b, "data", "access_token"))))
    check("it is me", of(b, "data", "email") == me[0], (s, b))


def docmost(me):
    wait("/api/health", ok=lambda s: s == 200)
    if not again:
        s, b = visit("POST", "/api/auth/setup", body={"workspaceName": "Kept", "name": "Someone", "email": MAIL, "password": SECRET})
        check("the first visitor makes the account", s == 200, (s, b))
    s, b = visit("POST", "/api/auth/setup", body={"workspaceName": "Other", "name": "Visitor", "email": "visitor@example.com", "password": SECRET})
    check("nobody else can set it up", s >= 400, (s, b))
    check("wrong password", visit("POST", "/api/auth/login", body={"email": MAIL, "password": "not-this-one"})[0] == 401)
    p = Person()
    s, b = p.ask("POST", "/api/auth/login", body={"email": MAIL, "password": SECRET})
    check("sign-in", s == 200, (s, b))
    s, b = p.ask("POST", "/api/users/me", body={})
    check("it is me", MAIL in b, (s, b))


def dolibarr(me):
    b = wait("/", ok=lambda s: s == 200)
    for _ in range(60):  # it sets itself up behind the first page
        if "password" in fields(b):
            break
        time.sleep(5)
        b = visit("GET", "/")[1]

    def login(password):
        p = Person()
        s, b = p.ask("GET", "/")
        f = {**fields(b), "username": me[0], "password": password}
        return p.ask("POST", "/index.php?mainmenu=home", headers=FORM, body=urllib.parse.urlencode(f))

    s, b = visit("GET", "/install/")
    check("nobody else can set it up", s >= 400 or "install.lock" in b, (s, b))
    check("wrong password", "logout.php" not in login("not-this-one")[1])
    s, b = login(me[1])
    check("sign-in", s == 200 and "logout.php" in b, (s, b))


def espocrm(me):
    wait("/", ok=lambda s: s == 200)

    def login(password):
        both = base64.b64encode(f"{me[0]}:{password}".encode()).decode()
        return visit("GET", "/api/v1/App/user", headers={"Espo-Authorization": both, "Authorization": "Basic " + both})

    check("wrong password", login("not-this-one")[0] == 401)
    s, b = login(me[1])
    check("sign-in", s == 200 and of(b, "user", "userName") == me[0], (s, b))


def firefly_iii(me):
    wait("/login", ok=lambda s: s == 200)
    if not again:
        p = Person()
        s, b = p.ask("GET", "/register")
        s, b = p.ask("POST", "/register", headers=FORM, body=form(_token=token(b), email=MAIL, password=SECRET, password_confirmation=SECRET))
        check("the first visitor makes the account", s == 200 and "password_confirmation" not in b, (s, b))
    s, b = visit("GET", "/register")
    check("nobody else can sign up", "password_confirmation" not in b, (s, b))

    def login(password):
        p = Person()
        s, b = p.ask("GET", "/login")
        p.ask("POST", "/login", headers=FORM, body=form(_token=token(b), email=MAIL, password=password))
        return p.ask("GET", "/profile")

    check("wrong password", MAIL not in login("not-this-one")[1])
    s, b = login(SECRET)
    check("sign-in", s == 200 and MAIL in b, (s, b))


def flowise(me):
    wait("/api/v1/ping", ok=lambda s: s == 200)
    if not again:
        s, b = visit("POST", "/api/v1/account/register", body={"user": {"name": "Someone", "email": MAIL, "type": "pro", "credential": SECRET}})
        check("the first visitor makes the account", s in (200, 201), (s, b))
    s, b = visit("POST", "/api/v1/account/register", body={"user": {"name": "Visitor", "email": "visitor@example.com", "type": "pro", "credential": SECRET}})
    check("nobody else can sign up", s >= 400, (s, b))
    check("wrong password", visit("POST", "/api/v1/auth/login", body={"email": MAIL, "password": "not-this-one"})[0] >= 400)
    p = Person()
    s, b = p.ask("POST", "/api/v1/auth/login", body={"email": MAIL, "password": SECRET})
    check("sign-in", s == 200, (s, b))
    s, b = p.ask("GET", "/api/v1/chatflows", headers={"x-request-from": "internal"})
    check("it stays signed in", s == 200, (s, b))


def forgejo(me):
    wait("/api/healthz", ok=lambda s: s == 200)
    if not again:
        p = Person()
        s, b = p.ask("GET", "/user/sign_up")
        f = {**fields(b), "user_name": "someone", "email": MAIL, "password": SECRET, "retype": SECRET}
        s, b = p.ask("POST", "/user/sign_up", headers=FORM, body=urllib.parse.urlencode(f))
        check("the first who registers", s == 200, (s, b))

    def login(password):
        p = Person()
        s, b = p.ask("GET", "/user/login")
        p.ask("POST", "/user/login", headers=FORM, body=urllib.parse.urlencode({**fields(b), "user_name": "someone", "password": password}))
        return p.ask("GET", "/admin", follow=0)[0]  # anybody else is sent to the sign-in

    check("wrong password", login("not-this-one") != 200)
    check("sign-in, and it is the admin", login(SECRET) == 200)


def ghost(me):
    api = "/ghost/api/admin/"
    wait(api + "site/", ok=lambda s: s == 200)
    if not again:
        s, b = visit("POST", api + "authentication/setup/", body={"setup": [{"name": "Someone", "email": MAIL, "password": SECRET, "blogTitle": "Kept"}]})
        check("the first visitor makes the account", s == 201, (s, b))
    s, b = visit("POST", api + "authentication/setup/", body={"setup": [{"name": "Visitor", "email": "visitor@example.com", "password": SECRET, "blogTitle": "X"}]})
    check("nobody else can set it up", s >= 400, (s, b))
    check("wrong password", visit("POST", api + "session/", body={"username": MAIL, "password": "not-this-one"})[0] >= 400)
    p = Person()
    s, b = p.ask("POST", api + "session/", body={"username": MAIL, "password": SECRET})
    check("sign-in", s == 201, (s, b))
    s, b = p.ask("GET", api + "users/me/")
    check("it is me", MAIL in b, (s, b))


def grafana(me):
    wait("/api/health", ok=lambda s: s == 200)
    closed("/api/search")
    check("wrong password", visit("POST", "/login", body={"user": me[0], "password": "not-this-one"})[0] == 401)
    p = Person()
    s, b = p.ask("POST", "/login", body={"user": me[0], "password": me[1]})
    check("sign-in", s == 200, (s, b))
    s, b = p.ask("GET", "/api/user")
    check("it is me", of(b, "login") == me[0], (s, b))


def kanboard(me):
    wait("/login", ok=lambda s: s == 200)

    def login(password):
        p = Person()
        s, b = p.ask("GET", "/login")
        f = {**fields(b), "username": me[0], "password": password}
        p.ask("POST", "/?controller=AuthController&action=check", headers=FORM, body=urllib.parse.urlencode(f))
        return p.ask("GET", "/dashboard")

    check("wrong password", "logout" not in login("not-this-one")[1])
    s, b = login(me[1])
    check("sign-in", s == 200 and "logout" in b, (s, b))


def linkding(me):
    wait("/health", ok=lambda s: s == 200)

    def login(password):
        p = Person()
        s, b = p.ask("GET", "/login/")
        p.ask("POST", "/login/", headers=FORM, body=urllib.parse.urlencode({**fields(b), "username": me[0], "password": password}))
        return p, *p.ask("GET", "/bookmarks")

    check("wrong password", "logout" not in login("not-this-one")[2])
    p, s, b = login(me[1])
    check("sign-in", s == 200 and "logout" in b, (s, b))
    if again:
        check("still there", "Kept bookmark" in b, b)
    else:
        s, b = p.ask("GET", "/bookmarks/new")
        f = {**fields(b), "url": "https://example.com/kept", "title": "Kept bookmark"}
        s, b = p.ask("POST", "/bookmarks/new", headers=FORM, body=urllib.parse.urlencode(f))
        check("test data", s == 200 and "Kept bookmark" in p.ask("GET", "/bookmarks")[1], (s, b))


def listmonk(me):
    wait("/admin/login", ok=lambda s: s == 200)
    s, b = visit("GET", "/api/lists")
    check("closed without a sign-in", s in (401, 403) or "password" in b, (s, b))

    def login(password):
        p = Person()
        s, b = p.ask("GET", "/admin/login")
        p.ask("POST", "/admin/login", headers=FORM, body=urllib.parse.urlencode({**fields(b), "username": me[0], "password": password}))
        return p.ask("GET", "/api/lists")

    check("wrong password", not of(login("not-this-one")[1], "data", "results"))
    s, b = login(me[1])
    check("sign-in", s == 200 and of(b, "data", "results"), (s, b))


def mattermost(me):
    api = "/api/v4/"
    wait(api + "system/ping", ok=lambda s: s == 200)
    if not again:
        s, b = visit("POST", api + "users", body={"email": MAIL, "username": "someone", "password": SECRET})
        check("the first visitor makes the account", s == 201, (s, b))
    s, b = visit("POST", api + "users", body={"email": "visitor@example.com", "username": "visitor", "password": SECRET})
    check("nobody else can sign up", s >= 400, (s, b))
    check("wrong password", visit("POST", api + "users/login", body={"login_id": MAIL, "password": "not-this-one"})[0] == 401)
    p = Person()
    s, b = p.ask("POST", api + "users/login", body={"login_id": MAIL, "password": SECRET})
    check("sign-in", s == 200, (s, b))
    s, b = p.ask("GET", api + "users/me", headers={"X-Requested-With": "XMLHttpRequest"})
    check("it is the admin", "system_admin" in str(of(b, "roles")), (s, b))


def memos(me):
    wait("/healthz", ok=lambda s: s == 200)
    if not again:
        s, b = visit("POST", "/api/users", body={"username": "someone", "password": SECRET})
        check("the first visitor makes the account", s == 200, (s, b))
    way = {"passwordCredentials": {"username": "someone", "password": "not-this-one"}}
    check("wrong password", visit("POST", "/api/auth/signin", body=way)[0] >= 400)
    way["passwordCredentials"]["password"] = SECRET
    s, b = visit("POST", "/api/auth/signin", body=way)
    check("sign-in", s == 200 and "someone" in b, (s, b))


def metabase(me):
    b = wait("/api/health", ok=lambda s: s == 200)
    s, b = visit("GET", "/api/session/properties")
    if not again:
        s, b = visit("POST", "/api/setup", body={"token": of(b, "setup-token"), "prefs": {"site_name": "Kept", "allow_tracking": False},
                                                 "user": {"first_name": "Some", "last_name": "One", "email": MAIL, "password": SECRET, "site_name": "Kept"}})
        check("the first visitor makes the account", s == 200, (s, b))
        s, b = visit("POST", "/api/setup", body={"token": "00000000-0000-0000-0000-000000000000", "prefs": {"site_name": "X"},
                                                 "user": {"first_name": "V", "last_name": "V", "email": "visitor@example.com", "password": SECRET}})
        check("nobody else can set it up", s >= 400, (s, b))
    check("wrong password", visit("POST", "/api/session", body={"username": MAIL, "password": "not-this-one"})[0] == 401)
    p = Person()
    s, b = p.ask("POST", "/api/session", body={"username": MAIL, "password": SECRET})
    check("sign-in", s == 200, (s, b))
    s, b = p.ask("GET", "/api/user/current")
    check("it is me", of(b, "email") == MAIL, (s, b))


def miniflux(me):
    wait("/healthcheck", ok=lambda s: s == 200)

    def login(password):
        p = Person()
        s, b = p.ask("GET", "/")
        p.ask("POST", "/login", headers=FORM, body=urllib.parse.urlencode({**fields(b), "username": me[0], "password": password}))
        return p.ask("GET", "/unread")

    check("wrong password", "logout" not in login("not-this-one")[1])
    s, b = login(me[1])
    check("sign-in", s == 200 and "logout" in b, (s, b))


def n8n(me):
    wait("/healthz/readiness", ok=lambda s: s == 200)
    if not again:
        s, b = visit("POST", "/rest/owner/setup", body={"email": MAIL, "firstName": "Some", "lastName": "One", "password": SECRET})
        check("the first visitor makes the account", s == 200, (s, b))
    s, b = visit("POST", "/rest/owner/setup", body={"email": "visitor@example.com", "firstName": "V", "lastName": "V", "password": SECRET})
    check("nobody else can set it up", s >= 400, (s, b))
    check("wrong password", visit("POST", "/rest/login", body={"emailOrLdapLoginId": MAIL, "password": "not-this-one"})[0] == 401)
    p = Person()
    s, b = p.ask("POST", "/rest/login", body={"emailOrLdapLoginId": MAIL, "password": SECRET})
    check("sign-in", s == 200, (s, b))
    s, b = p.ask("GET", "/rest/login")
    check("it stays signed in", of(b, "data", "email") == MAIL, (s, b))


def nextcloud(me):
    wait("/status.php", ok=lambda s: s == 200)
    for _ in range(60):
        if of(visit("GET", "/status.php")[1], "installed"):
            break
        time.sleep(5)

    def login(password):
        p = Person()
        s, b = p.ask("GET", "/login")
        found = re.search(r'data-requesttoken="([^"]*)"', b)
        p.ask("POST", "/login", headers=FORM, body=form(user=me[0], password=password, requesttoken=html.unescape(found[1]) if found else ""))
        return p.ask("GET", "/settings/user")

    check("wrong password", 'data-user="' + me[0] not in login("not-this-one")[1])
    s, b = login(me[1])
    check("sign-in", s == 200 and 'data-user="' + me[0] in b, (s, b))
    s, b = visit("GET", "/ocs/v2.php/cloud/user?format=json", headers={"OCS-APIRequest": "true", **basic(me[0], me[1])})
    check("its clients can sign in", of(b, "ocs", "data", "id") == me[0], (s, b))


def nocodb(me):
    api = "/api/v1/auth/user/"
    wait("/api/v1/health", ok=lambda s: s == 200)
    if not again:
        s, b = visit("POST", api + "signup", body={"email": MAIL, "password": SECRET, "firstname": "Some", "lastname": "One"})
        check("the first visitor makes the account", s == 200, (s, b))
    check("wrong password", visit("POST", api + "signin", body={"email": MAIL, "password": "not-this-one"})[0] >= 400)
    s, b = visit("POST", api + "signin", body={"email": MAIL, "password": SECRET})
    check("sign-in", s == 200, (s, b))
    s, b = visit("GET", api + "me", headers={"xc-auth": str(of(b, "token"))})
    check("it is me", of(b, "email") == MAIL, (s, b))


def ntfy(me):
    wait("/v1/health", ok=lambda s: s == 200)
    if not again:
        s, b = visit("PUT", "/keptTopicOfMine", body="It has to stay.")
        check("a message", s == 200, (s, b))
    s, b = visit("GET", "/keptTopicOfMine/json?poll=1")
    check("it is there", "It has to stay." in b, (s, b))


def open_webui(me):
    api = "/api/v1/auths/"
    wait("/health", ok=lambda s: s == 200)
    if not again:
        s, b = visit("POST", api + "signup", body={"name": "Someone", "email": MAIL, "password": SECRET})
        check("the first visitor makes the account", of(b, "role") == "admin", (s, b))
    s, b = visit("POST", api + "signup", body={"name": "Visitor", "email": "visitor@example.com", "password": SECRET})
    check("nobody else can sign up", s >= 400 or of(b, "role") == "pending", (s, b))
    check("wrong password", visit("POST", api + "signin", body={"email": MAIL, "password": "not-this-one"})[0] >= 400)
    s, b = visit("POST", api + "signin", body={"email": MAIL, "password": SECRET})
    check("sign-in", s == 200, (s, b))
    s, b = visit("GET", api, headers=bearer(str(of(b, "token"))))
    check("it is the admin", of(b, "role") == "admin", (s, b))


def paperless_ngx(me):
    wait("/accounts/login/", ok=lambda s: s == 200)
    closed("/api/documents/")

    def login(password):
        p = Person()
        s, b = p.ask("GET", "/accounts/login/")
        p.ask("POST", "/accounts/login/", headers=FORM, body=urllib.parse.urlencode({**fields(b), "login": me[0], "password": password}))
        return p.ask("GET", "/api/ui_settings/")

    check("wrong password", login("not-this-one")[0] in (401, 403))
    s, b = login(me[1])
    check("sign-in", s == 200 and me[0] in b, (s, b))


def planka(me):
    wait("/", ok=lambda s: s == 200)
    check("wrong password", visit("POST", "/api/access-tokens", body={"emailOrUsername": me[0], "password": "not-this-one"})[0] == 401)
    s, b = visit("POST", "/api/access-tokens", body={"emailOrUsername": me[0], "password": me[1]})
    check("sign-in", s == 200 or s == 403 and "erms" in b, (s, b))  # the first time it shows its terms


def qdrant(me):
    wait("/healthz", ok=lambda s: s == 200)
    closed("/collections")
    h = {"api-key": me[1]}
    if not again:
        s, b = visit("PUT", "/collections/kept", headers=h, body={"vectors": {"size": 4, "distance": "Dot"}})
        check("test data", s == 200, (s, b))
    s, b = visit("GET", "/collections", headers=h)
    check("with the key, and still there", "kept" in b, (s, b))


def snipe_it(me):
    wait("/health", ok=lambda s: s == 200)
    if not again:
        p = Person()
        s, b = p.ask("GET", "/setup")
        s, b = p.ask("GET", "/setup/migrate")
        s, b = p.ask("GET", "/setup/user")
        f = {**fields(b), "site_name": "Kept", "email_domain": "example.com", "email_format": "filastname", "username_format": "filastname", "first_name": "Some",
             "last_name": "One", "email": MAIL, "username": "someone", "password": SECRET, "password_confirmation": SECRET, "default_currency": "USD",
             "locale": "en-US"}
        s, b = p.ask("POST", "/setup/user", headers=FORM, body=urllib.parse.urlencode(f))
        check("the first visitor makes the account", s == 200 and "password_confirmation" not in b, (s, b))
    check("nobody else can set it up", "password_confirmation" not in visit("GET", "/setup/user")[1])

    def login(password):
        p = Person()
        s, b = p.ask("GET", "/login")
        p.ask("POST", "/login", headers=FORM, body=urllib.parse.urlencode({**fields(b), "username": "someone", "password": password}))
        return p.ask("GET", "/account/profile")

    check("wrong password", MAIL not in login("not-this-one")[1])
    s, b = login(SECRET)
    check("sign-in", s == 200 and MAIL in b, (s, b))


def stirling_pdf(me):
    wait("/api/v1/info/status", ok=lambda s: s in (200, 401))
    check("wrong password", visit("POST", "/api/v1/auth/login", body={"username": me[0], "password": "not-this-one"})[0] in (401, 403))
    s, b = visit("POST", "/api/v1/auth/login", body={"username": me[0], "password": me[1]})
    check("sign-in", s == 200 and of(b, "session", "access_token"), (s, b))
    s, b = visit("GET", "/api/v1/auth/me", headers=bearer(str(of(b, "session", "access_token"))))
    check("it is me", me[0] in b, (s, b))


def trilium(me):
    wait("/api/health-check", ok=lambda s: s == 200)
    if not again:
        p = Person()
        s, b = p.ask("POST", "/api/setup/new-document", body={})
        check("the first visitor begins", s in (200, 201, 204), (s, b))
        s, b = p.ask("POST", "/set-password", headers=FORM, body=form(password1=SECRET, password2=SECRET))
        check("and sets the password", s == 200, (s, b))

    closed("/api/options")
    check("wrong password", visit("POST", "/login", headers=FORM, body=form(password="not-this-one"))[0] == 401)
    p = Person()
    s, b = p.ask("POST", "/login", headers=FORM, body=form(password=SECRET))
    check("sign-in", s == 200, (s, b))
    s, b = p.ask("GET", "/api/options")
    check("it stays signed in", s == 200, (s, b))


def umami(me):
    wait("/api/heartbeat", ok=lambda s: s == 200)
    check("wrong password", visit("POST", "/api/auth/login", body={"username": me[0], "password": "not-this-one"})[0] == 401)
    s, b = visit("POST", "/api/auth/login", body={"username": me[0], "password": me[1]})
    check("sign-in", s == 200, (s, b))
    s, b = visit("POST", "/api/auth/verify", headers=bearer(str(of(b, "token"))))
    check("it is me", me[0] in b, (s, b))


def vikunja(me):
    wait("/api/v1/info", ok=lambda s: s == 200)
    if not again:
        s, b = visit("POST", "/api/v1/register", body={"username": "someone", "email": MAIL, "password": SECRET})
        check("a new account", s == 200, (s, b))
    check("wrong password", visit("POST", "/api/v1/login", body={"username": "someone", "password": "not-this-one"})[0] >= 400)
    s, b = visit("POST", "/api/v1/login", body={"username": "someone", "password": SECRET})
    check("sign-in", s == 200, (s, b))
    s, b = visit("GET", "/api/v1/user", headers=bearer(str(of(b, "token"))))
    check("it is me", of(b, "username") == "someone", (s, b))


def waha(me):
    wait("/ping", ok=lambda s: s == 200)
    closed("/dashboard/", "/api/sessions")
    check("wrong password", visit("GET", "/dashboard/", headers=basic(me[0], "not-this-one"))[0] == 401)
    s, b = visit("GET", "/dashboard/", headers=basic(me[0], me[1]))
    check("sign-in", s == 200, (s, b))


def wordpress(me):
    wait("/wp-login.php", ok=lambda s: s == 200)
    if not again:
        s, b = visit("POST", "/wp-admin/install.php?step=2", headers=FORM, body=form(
            weblog_title="Kept", user_name="someone", admin_password=SECRET, admin_password2=SECRET, pw_weak="1", admin_email=MAIL, language="", blog_public="0"))
        check("the first visitor makes the account", s == 200 and "wp-login.php" in b, (s, b))

    def login(password):
        p = Person()
        p.ask("GET", "/wp-login.php")
        p.ask("POST", "/wp-login.php", headers=FORM, body=form(log="someone", pwd=password, testcookie="1"))
        return p.ask("GET", "/wp-admin/profile.php")

    check("wrong password", MAIL not in login("not-this-one")[1])
    s, b = login(SECRET)
    check("sign-in", s == 200 and MAIL in b, (s, b))


class Socket:
    """socket.io with plain requests, the way a browser begins."""

    def __init__(self):
        self.person, self.path, self.count = Person(), "/socket.io/?EIO=4&transport=polling", 0
        s, b = self.person.ask("GET", self.path, headers={"Origin": site()})
        self.path += "&sid=" + str(of(b[1:], "sid"))
        self.send("40")

    def send(self, text):
        return self.person.ask("POST", self.path, headers={"Content-Type": "text/plain;charset=UTF-8"}, body=text)

    def call(self, *words, seconds=60):
        mark, self.count, end = f"43{self.count}[", self.count + 1, time.time() + seconds
        self.send("42" + mark[2:-1] + json.dumps(words))
        while time.time() < end:
            s, b = self.person.ask("GET", self.path, headers={"Origin": site()})
            for one in b.split("\x1e"):
                if one == "2":
                    self.send("3")
                if one.startswith(mark):
                    return json.loads(one[len(mark) - 1:])[0]
            if s != 200:
                return {"ok": False, "msg": f"{s} {b[:200]}"}
        return {"ok": False, "msg": "no answer"}


def uptime_kuma(me):
    b = wait("/api/entry-page", ok=lambda s: s == 200)
    if of(b, "type") == "setup-database":
        s, b = visit("POST", "/setup-database", body={"dbConfig": {"type": "sqlite"}})
        check("the first visitor picks the database", s == 200, (s, b))
        for _ in range(60):  # it starts again with it
            time.sleep(5)
            s, b = visit("GET", "/api/entry-page")
            if s == 200 and of(b, "type") != "setup-database":
                break
    if not again:
        got = Socket().call("setup", "someone", SECRET)
        check("the first visitor makes the account", got.get("ok"), got)
    got = Socket().call("setup", "visitor", SECRET)
    check("nobody else can set it up", not got.get("ok"), got)
    way = {"username": "someone", "password": "not-this-one", "token": ""}
    got = Socket().call("login", way)
    check("wrong password", not got.get("ok") and got.get("msg") != "no answer", got)
    them = Socket()
    got = them.call("login", {**way, "password": SECRET})
    check("sign-in", got.get("ok"), got)
    got = them.call("getSettings")
    check("it stays signed in", got.get("ok"), got)


def vaultwarden(me):
    wait("/alive", ok=lambda s: s == 200)
    proof, sealed = base64.b64encode(b"Kept-Password-2026-Kept-Password").decode(), "2." + "|".join(base64.b64encode(b"\1" * n).decode() for n in (16, 32, 32))
    if not again:
        s, b = visit("POST", "/identity/accounts/register/send-verification-email", body={"email": MAIL, "name": "Someone", "receiveMarketingEmails": False})
        s, b = visit("POST", "/identity/accounts/register/finish", body={
            "email": MAIL, "emailVerificationToken": b.strip().strip('"'), "masterPasswordHash": proof, "masterPasswordHint": None, "userSymmetricKey": sealed,
            "userAsymmetricKeys": {"encryptedPrivateKey": sealed, "publicKey": base64.b64encode(b"\2" * 294).decode()}, "kdf": 0, "kdfIterations": 600000})
        check("a new account", s == 200, (s, b))

    def login(password):
        return visit("POST", "/identity/connect/token", headers=FORM, body=form(
            grant_type="password", username=MAIL, password=password, scope="api offline_access", client_id="web", device_type="10",
            device_identifier="5f0c2a4e-7d53-4c3a-9b59-3b2b7c1f6a10", device_name="chrome"))

    check("wrong password", login(base64.b64encode(b"not-this-one").decode())[0] == 400)
    s, b = login(proof)
    check("sign-in", s == 200, (s, b))
    s, b = visit("GET", "/api/accounts/profile", headers=bearer(str(of(b, "access_token"))))
    check("it is me", MAIL in b, (s, b))


def odoo(me):
    at = "/web/database/"
    wait(at + "manager", ok=lambda s: s == 200)
    s, b = visit("POST", at + "backup", headers=FORM, body=form(master_pwd="not-this-one", name="kept", backup_format="zip"))
    check("the database manager wants its password", s >= 400 and "bad admin password" in b, (s, re.sub(r"\s+", " ", b)[-600:]))
    if not again:
        s, b = visit("POST", at + "create", headers=FORM, timeout=600, body=form(
            master_pwd=me[1], name="kept", login=MAIL, password=SECRET, phone="", lang="en_US", country_code=""))
        check("the first page makes the database", s == 200, (s, re.sub(r"\s+", " ", b)[-600:]))

    def login(password):
        p = Person()
        s, b = p.ask("GET", "/web/login")
        p.ask("POST", "/web/login", headers=FORM, timeout=300, body=form(csrf_token=token(b, "csrf_token"), login=MAIL, password=password, redirect=""))
        return p.ask("POST", "/web/session/get_session_info", body={"jsonrpc": "2.0", "method": "call", "params": {}})

    check("wrong password", of(login("not-this-one")[1], "result", "username") != MAIL)
    s, b = login(SECRET)
    check("sign-in", of(b, "result", "username") == MAIL, (s, b))


def changedetection(me):
    wait("/", ok=lambda s: s == 200)
    if not again:
        p = Person()
        s, b = p.ask("GET", "/settings")
        s, b = p.ask("POST", "/settings", headers=FORM, body=urllib.parse.urlencode({**fields(b), "application-password": SECRET}))
        check("a password is set", s == 200, (s, b))

    def login(password):
        p = Person()
        s, b = p.ask("GET", "/login")
        p.ask("POST", "/login", headers=FORM, body=urllib.parse.urlencode({**fields(b), "password": password}))
        return p.ask("GET", "/settings")

    s, b = visit("GET", "/settings")
    check("closed without a sign-in", "application-password" not in b, (s, re.sub(r"\s+", " ", b)[:600]))
    check("wrong password", "application-password" not in login("not-this-one")[1])
    s, b = login(SECRET)
    check("sign-in", s == 200 and "application-password" in b, (s, re.sub(r"\s+", " ", b)[:600]))


if __name__ == "__main__":
    words = [w for w in sys.argv[1:] if w != "--again"]
    if len(words) != 4:
        sys.exit(__doc__)
    again, BASE = "--again" in sys.argv, words[1].rstrip("/")
    globals()[words[0].replace("-", "_")]((words[2], words[3]))
    print("BAD: " + "; ".join(bad) if bad else "all right")
    sys.exit(1 if bad else 0)
